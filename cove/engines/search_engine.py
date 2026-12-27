import os
import time
from typing import Optional, Union, List

import numpy as np
from PIL import Image, ImageOps
from tokenizers import Tokenizer

from config.vision_config import CONFIG, VisionConfig, get_logger
from config.hardware import cpu_config
from config.runtime import create_session, create_sessions, quality_of
from engines.image_io import read_image
from engines.search_match import MatchJudge, why_unsearchable

logger = get_logger(__name__)


# (model id, image file, text file), best first. Embeddings from different models are NOT interchangeable,
# so anything that persists vectors records `SearchEngine.model_id` and rebuilds when it changes.
# ViT-B/16 (full precision) vs the legacy ViT-B/32 (int8): COCO-1k text->image Recall@1 51% vs 39%.
CLIP_MODELS = (
    ("clip-vit-b16-fp32", "clip_b16_image.onnx", "clip_b16_text.onnx"),
    ("clip-vit-b32-int8", "clip_image.onnx", "clip_text.onnx"),
)
LEGACY_MODEL_ID = CLIP_MODELS[-1][0]


def resolve_clip_model(model_dir: str):
    """Pick the best CLIP model whose files are present (COVE_CLIP_MODEL=b32 forces the legacy one)."""
    forced = os.getenv("COVE_CLIP_MODEL", "").lower()
    candidates = CLIP_MODELS[-1:] if forced in ("b32", "legacy") else CLIP_MODELS
    for model_id, image_file, text_file in candidates:
        if os.path.isfile(os.path.join(model_dir, image_file)) and os.path.isfile(os.path.join(model_dir, text_file)):
            return model_id, os.path.join(model_dir, image_file), os.path.join(model_dir, text_file)
    model_id, image_file, text_file = candidates[0]
    return model_id, os.path.join(model_dir, image_file), os.path.join(model_dir, text_file)


# Photos are embedded from three views, averaged: the centre crop, the whole photo squeezed to a square, and the whole
# photo on a square background. A centre crop alone cuts off the sides. COCO captions, 5,000 photos: right photo in the
# top 10 for 69% instead of 65%. Costs three encoder passes, so only fast GPUs use it.
MULTI_VIEW_SUFFIX = "+views3"
_BACKGROUND = (122, 116, 104)       # CLIP's mean colour


def _open_photo(image_input: Union[str, Image.Image]) -> Image.Image:
    """RGB image the right way up. OpenCV is the fallback for damaged files that Pillow refuses."""
    if not isinstance(image_input, str):
        return image_input.convert("RGB")
    try:
        with Image.open(image_input) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode.startswith("I"):                     # 16-bit: convert("RGB") would clip instead of scaling
                img = Image.fromarray((np.asarray(img).astype("float32") / 257).clip(0, 255).astype("uint8"))
            return img.convert("RGB")
    except Exception:
        pixels = read_image(image_input)
        if pixels is None:
            raise
        return Image.fromarray(np.ascontiguousarray(pixels[:, :, ::-1]))


def _half_precision(model_file: str, cfg) -> str:
    """NVIDIA GPUs run the image encoder twice as fast in half precision, with the same embeddings (cosine 0.9999).
    The converted copy is made once and kept next to the original; without it the original is used."""
    if "CUDAExecutionProvider" not in cfg.providers[:1] or "int8" in model_file:
        return model_file
    half = f"{os.path.splitext(model_file)[0]}.fp16.onnx"
    if os.path.isfile(half) and os.path.getmtime(half) >= os.path.getmtime(model_file):
        return half
    temp = f"{half}.{os.getpid()}.tmp"
    try:
        import onnx
        from onnxruntime.transformers.float16 import convert_float_to_float16
        logger.info("Preparing the search model for this GPU (once)...")
        onnx.save(convert_float_to_float16(onnx.load(model_file), keep_io_types=True), temp)
        os.replace(temp, half)
        return half
    except Exception as exc:
        logger.warning("Could not prepare a half-precision search model: %s", exc)
        if os.path.exists(temp):
            os.remove(temp)
        return half if os.path.isfile(half) else model_file       # the other service may have just made it


_CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
_CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)


class SearchEngine:
    def __init__(self, model_dir: str = CONFIG.model_dir, config: VisionConfig = CONFIG):
        self.config = config
        self.model_dir = model_dir

        self.model_id, image_model, text_model = resolve_clip_model(self.model_dir)
        tokenizer_path = os.path.join(self.model_dir, "tokenizer.json")

        # Which providers / threads / batch size to use was measured for this machine (config/runtime.py).
        profile = self.config.runtime_profile
        image_cfg = profile.config if profile else cpu_config("cpu", os.cpu_count() or 1, 8)
        self.batch_size = profile.clip_batch_size if profile else 8
        self.providers = image_cfg.providers
        # The text encoder shares an NVIDIA GPU with the image encoder if it has the memory. Elsewhere it runs on the CPU: it is tiny (77
        # tokens), and other accelerators would add a start-up/compile cost for a second model.
        if "CUDAExecutionProvider" in image_cfg.providers[:1] and not (profile and profile.low_vram):
            text_cfg = image_cfg
        else:
            text_cfg = cpu_config("cpu-text", min(4, image_cfg.intra_threads if not image_cfg.accelerator else (os.cpu_count() or 2)), 1)

        logger.info("Loading CLIP models (%s) from %s on %s (batch %d)", self.model_id, self.model_dir, image_cfg.name, self.batch_size)
        try:
            # `image_cfg.sessions` replicas of the image encoder work on different batches at the same time (data
            # parallelism) so that every core stays busy; the benchmarked config says how many are worth having.
            self.img_sessions = create_sessions(_half_precision(image_model, image_cfg), image_cfg)
            self.img_session = self.img_sessions[0]
            self.txt_session = create_session(text_model, text_cfg)
            self.tokenizer = Tokenizer.from_file(tokenizer_path)
            self.tokenizer.enable_padding(length=77)
            self.tokenizer.enable_truncation(max_length=77)
            self.judge = MatchJudge(self.get_text_embedding)
        except Exception as exc:
            logger.exception("Failed to load CLIP models: %s", exc)
            raise

        inp = self.img_session.get_inputs()[0]
        self._img_input_name = inp.name
        self._target_h = inp.shape[2] if len(inp.shape) > 2 and isinstance(inp.shape[2], int) else 224
        self._target_w = inp.shape[3] if len(inp.shape) > 3 and isinstance(inp.shape[3], int) else 224
        self._batching_ok = True   # flips to False if the model turns out to accept only batch size 1

    def _preprocess(self, image_input: Union[str, Image.Image]) -> np.ndarray:
        """Standard CLIP ViT preprocessing -> float32 [3, H, W]:
        1. Aspect-ratio preserving resize (shortest edge to target size) with Bicubic interpolation.
        2. Center crop to square input dimensions.
        3. Pixel rescaling to [0, 1].
        4. Standard OpenAI CLIP normalization.
        """
        img = _open_photo(image_input)

        target_h, target_w = self._target_h, self._target_w
        w, h = img.size
        if w < h:
            new_w = target_w
            new_h = max(target_h, int(h * (target_w / w)))
        else:
            new_h = target_h
            new_w = max(target_w, int(w * (target_h / h)))
        img = img.resize((new_w, new_h), Image.Resampling.BICUBIC)

        left = (new_w - target_w) // 2
        top = (new_h - target_h) // 2
        img = img.crop((left, top, left + target_w, top + target_h))

        data = (np.array(img, dtype=np.float32) / 255.0 - _CLIP_MEAN) / _CLIP_STD
        return np.ascontiguousarray(np.transpose(data, (2, 0, 1)))

    def _preprocess_views(self, image_input: Union[str, Image.Image]) -> np.ndarray:
        """The three views of a photo (see MULTI_VIEW_SUFFIX) -> float32 [3, 3, H, W]."""
        img = _open_photo(image_input)
        size = (self._target_w, self._target_h)
        whole = Image.new("RGB", size, _BACKGROUND)
        fitted = ImageOps.contain(img, size, Image.Resampling.BICUBIC)
        whole.paste(fitted, ((size[0] - fitted.width) // 2, (size[1] - fitted.height) // 2))
        return np.stack([self._preprocess(view) for view in (img, img.resize(size, Image.Resampling.BICUBIC), whole)])

    @property
    def multi_view(self) -> bool:
        return quality_of(self.config) == "high"

    @property
    def photo_model_id(self) -> str:
        """Identifies how photos are embedded; stored with the photo index."""
        return self.model_id + (MULTI_VIEW_SUFFIX if self.multi_view else "")

    def get_photo_embeddings(self, images: List[Union[str, Image.Image]]) -> List[Optional[np.ndarray]]:
        """Embeddings for library photos, as accurate as this machine can afford."""
        return self.get_image_embeddings(images, multi_view=self.multi_view)

    def _run_batch(self, batch: np.ndarray, session=None) -> np.ndarray:
        out = (session or self.img_session).run(None, {self._img_input_name: batch})[0]
        out = out.reshape(len(batch), -1)
        return out / (np.linalg.norm(out, axis=1, keepdims=True) + 1e-6)

    def get_image_embeddings(self, images: List[Union[str, Image.Image]], batch_size: Optional[int] = None,
                             multi_view: bool = False) -> List[Optional[np.ndarray]]:
        """L2-normalised 512-D CLIP vision embeddings for many images (None for any that fail to load).

        A small pipeline keeps every core busy: images are cut into batches; each batch is decoded/resized (in a pool of
        pre-processing threads) and then run on whichever model replica is free, while other batches are being
        pre-processed or run on the other replicas. With one replica this still overlaps the decoding of the next batch
        with the inference of the current one; with several (see config/hardware.py `parallel_session_candidates`)
        the CPU stays saturated instead of waiting on a single session's thread pool."""
        n = len(images)
        results: List[Optional[np.ndarray]] = [None] * n
        if n == 0:
            return results
        batch_size = max(1, batch_size or self.batch_size)
        sessions = list(getattr(self, "img_sessions", None) or [self.img_session])

        def prep(i):
            try:
                return i, self._preprocess_views(images[i]) if multi_view else self._preprocess(images[i])[None]
            except Exception as exc:
                logger.warning("Could not read image %s: %s", images[i] if isinstance(images[i], str) else "<frame>", exc)
                return i, None

        views = 3 if multi_view else 1

        def combine(embs):                                   # average the views of each image
            if views == 1:
                return embs
            mean = embs.reshape(-1, views, embs.shape[-1]).mean(axis=1)
            return mean / (np.linalg.norm(mean, axis=1, keepdims=True) + 1e-6)

        started = time.perf_counter()
        if n == 1:                                           # single image: no pipeline, lowest latency
            i, x = prep(0)
            if x is not None:
                try:
                    results[0] = combine(self._run_batch(x, sessions[0]))[0]
                except Exception as exc:
                    logger.exception("Image encoding failed: %s", exc)
            return results

        import queue
        from concurrent.futures import ThreadPoolExecutor
        free: "queue.Queue" = queue.Queue()                  # model replicas not currently running a batch
        for s in sessions:
            free.put(s)
        step = max(1, batch_size // views) if self._batching_ok else 1
        groups = [list(range(s0, min(s0 + step, n))) for s0 in range(0, n, step)]
        prep_workers = max(2, min(n, int(getattr(self.config, "effective_workers", 2) or 2)))

        def run_group(prep_pool, idxs):
            prepped = [r for r in prep_pool.map(prep, idxs) if r[1] is not None]
            if not prepped:
                return
            batch = np.concatenate([x for _, x in prepped])
            session = free.get()                              # waits only if every replica is busy
            try:
                try:
                    embs = self._run_batch(batch, session)
                except Exception as exc:
                    if len(batch) > 1:                     # model may only accept batch size 1 -> degrade gracefully, once
                        logger.warning("Batched CLIP inference failed (%s); switching to one image at a time", exc)
                        self._batching_ok = False
                        embs = np.concatenate([self._run_batch(x[None], session) for x in batch])
                    else:
                        logger.exception("Image encoding failed: %s", exc)
                        return
            finally:
                free.put(session)
            for (i, _), e in zip(prepped, combine(embs)):
                results[i] = e

        # replicas + 1 batches in flight: one is always being decoded while every replica is computing
        def safe_group(prep_pool, idxs):
            try:
                run_group(prep_pool, idxs)
            except Exception as exc:        # an unexpected failure in one batch leaves its images as None; the rest still finish
                logger.exception("Embedding batch of %d images failed: %s", len(idxs), exc)

        with ThreadPoolExecutor(max_workers=prep_workers) as prep_pool, \
                ThreadPoolExecutor(max_workers=len(sessions) + 1) as batch_pool:
            for f in [batch_pool.submit(safe_group, prep_pool, g) for g in groups]:
                f.result()
        profile = self.config.runtime_profile
        if profile is not None and n >= batch_size and not multi_view:          # feed real wall-clock throughput back (adapts to load / thermal throttling)
            profile.observe_throughput(n, time.perf_counter() - started)
        return results

    def get_image_embedding(self, image_input: Union[str, Image.Image]) -> Optional[np.ndarray]:
        """Computes the L2-normalized 512-D CLIP vision embedding for one image."""
        return self.get_image_embeddings([image_input])[0]

    def _encode_single_text(self, text: str) -> np.ndarray:
        encoding = self.tokenizer.encode(text)
        input_ids = np.array([encoding.ids], dtype=np.int64)
        inputs = {"input_ids": input_ids}
        if "attention_mask" in [i.name for i in self.txt_session.get_inputs()]:
            inputs["attention_mask"] = np.array([encoding.attention_mask], dtype=np.int64)

        outputs = self.txt_session.run(None, inputs)
        embedding = next((out for out in outputs if out.shape[-1] == 512), outputs[0]).flatten()
        norm = np.linalg.norm(embedding)
        return embedding / (norm + 1e-6)

    def why_unsearchable(self, query: str) -> Optional[str]:
        return why_unsearchable(query, self.tokenizer)

    def fair_scores(self, query_vector, pictures) -> np.ndarray:
        """Similarity of each picture to the query, comparable between pictures."""
        if self.model_id == LEGACY_MODEL_ID:
            return np.asarray(pictures, dtype="float32") @ np.asarray(query_vector, dtype="float32").ravel()
        return self.judge.fair_scores(query_vector, pictures)

    def is_weak(self, query_vector, pictures, total: int) -> bool:
        """Nothing in `pictures` clearly shows the query. The bar was measured for the current model only."""
        if self.model_id == LEGACY_MODEL_ID or len(pictures) == 0:
            return False
        return self.judge.is_weak(query_vector, pictures, total)

    def get_text_embedding(self, query: str) -> Optional[np.ndarray]:
        """
        Computes the L2-normalized 512-D CLIP text embedding.
        Uses prompt templating for short natural language queries to maximize retrieval quality.
        """
        try:
            q = query.strip()
            if not q:
                return None

            lower = q.lower()
            if lower.startswith("a photo of") or lower.startswith("a picture of"):
                # Already fully phrased prompt
                return self._encode_single_text(q)

            # Ensemble prompts to capture both literal and descriptive contexts
            templates = [q]
            words = q.split()
            starts_vowel = lower[0] in "aeiou" if lower else False
            article = "an" if starts_vowel else "a"
            if len(words) == 1:
                templates.extend([
                    f"a photo of {article} {q}",
                    f"a photograph of {article} {q}",
                    f"a picture of {article} {q}",
                    f"a close-up photo of {article} {q}",
                    f"a photo of the {q}",
                    f"a photo of {q}",
                ])
            else:
                templates.extend([
                    f"a photo of {q}",
                    f"a photograph of {q}",
                    f"a picture showing {q}",
                    f"an image of {q}",
                ])
                if not q[0].isupper():
                    templates.append(f"a photo of {article} {q}")

            vectors = [self._encode_single_text(t) for t in templates]
            avg = np.mean(vectors, axis=0)
            norm = np.linalg.norm(avg)
            return avg / (norm + 1e-6)

        except Exception as exc:
            logger.exception("Text encoding failed: %s", exc)
            return None
