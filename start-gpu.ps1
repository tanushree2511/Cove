<#
  Cove - native Windows launcher (NVIDIA GPU)

    start-gpu.bat              start Cove and open the browser (first run also installs everything)
    start-gpu.bat -Stop        stop Cove
    start-gpu.bat -Setup       repair / reinstall the environment, then start
    start-gpu.bat -NoBrowser   start without opening the browser
    start-gpu.bat -Port 9000   use another port for the web page (default 8088)

  Only processes started from this folder's .venv are ever stopped. If another program owns a port that Cove
  needs, the launcher reports it and exits.
#>
param([switch]$Stop, [switch]$Setup, [switch]$SetupOnly, [switch]$NoBrowser, [int]$Port = 8088)

$ErrorActionPreference = 'Stop'
$root   = $PSScriptRoot
$venv   = Join-Path $root '.venv'
$site   = Join-Path $venv 'Lib\site-packages'
$py     = Join-Path $venv 'Scripts\python.exe'
$node   = Join-Path $site 'nodejs_wheel\node.exe'
$capi   = Join-Path $site 'onnxruntime\capi'
$logs   = Join-Path $root '.logs'
$marker = Join-Path $venv '.cove-gpu-ready'

function Say($text, $color = 'Cyan') { Write-Host "[Cove] $text" -ForegroundColor $color }
function Invoke-Checked($what, [scriptblock]$command) {
    & $command
    if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)" }
}

# Cove's own top-level processes: launched from this .venv and running one of its three services.
function Get-CoveProcess {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='node.exe'" | Where-Object {
        $_.CommandLine -and
        $_.CommandLine.IndexOf("$venv\", [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
        $_.CommandLine -match 'uvicorn (api\.server:app|api:app)|vite\.js'
    }
}

function Stop-Cove {
    $found = @(Get-CoveProcess)
    foreach ($p in $found) { & taskkill.exe /T /F /PID $p.ProcessId | Out-Null }
    if ($found.Count) { Say "Stopped $($found.Count) Cove service(s)." } else { Say 'Cove is not running.' }
}

function Install-Cove {
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $uv) { throw 'uv is required for setup. Install it from https://docs.astral.sh/uv/ and run this again.' }
    Say 'Setting up the GPU environment (several GB on the first run)...'
    $env:UV_LINK_MODE = 'copy'
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("cove-setup-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory $tmp | Out-Null
    try {
        if (-not (Test-Path $py)) { Invoke-Checked 'Creating .venv' { uv venv --python 3.12 $venv } }

        # The CPU and GPU builds of onnxruntime overwrite each other, so only the GPU one may be installed.
        if (Test-Path (Join-Path $site 'onnxruntime-*.dist-info')) {
            Invoke-Checked 'Removing CPU onnxruntime' { uv pip uninstall --python $py onnxruntime onnxruntime-gpu }
        }
        # insightface depends on the CPU build; this override drops that dependency.
        $override = Join-Path $tmp 'overrides.txt'
        "onnxruntime ; sys_platform == 'never'" | Out-File $override -Encoding ascii
        # tokenizers 1.x removed enable_padding(), which Cove's search engine calls.
        Invoke-Checked 'Installing Python packages' {
            uv pip install --python $py --overrides $override -r (Join-Path $root 'requirements-gpu.txt') `
                'onnxruntime-gpu[cuda,cudnn]' 'tokenizers<1' 'nodejs-wheel-binaries>=24,<25'
        }

        # onnxruntime needs the Visual C++ runtime. If Windows lacks it, keep a private, signature-checked copy.
        if (-not (Test-Path "$env:SystemRoot\System32\msvcp140_1.dll") -and -not (Test-Path "$capi\msvcp140_1.dll")) {
            $vc = Join-Path $tmp 'vc'
            Invoke-Checked 'Downloading the Visual C++ runtime' {
                uv pip install --python $py --target $vc 'msvc-runtime==14.51.36231'
            }
            foreach ($name in 'msvcp140.dll', 'msvcp140_1.dll', 'vcruntime140.dll', 'vcruntime140_1.dll') {
                $dll = Get-ChildItem $vc -Recurse -Filter $name | Select-Object -First 1
                if (-not $dll) { throw "$name is missing from msvc-runtime" }
                $sig = Get-AuthenticodeSignature $dll.FullName
                if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') {
                    throw "$name is not validly signed by Microsoft"
                }
                Copy-Item $dll.FullName $capi
            }
        }

        $env:PATH = "$(Split-Path $node);$env:PATH"
        Push-Location (Join-Path $root 'frontend')
        try {
            Invoke-Checked 'Installing frontend packages' {
                & $node (Join-Path $site 'nodejs_wheel\lib\node_modules\npm\bin\npm-cli.js') ci --no-fund --no-audit
            }
        } finally { Pop-Location }
        New-Item -ItemType File -Force $marker | Out-Null
        Say 'Setup complete.' Green
    } finally { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }
}

function Start-CoveService($name, $exe, $arguments, $dir) {
    Start-Process $exe -ArgumentList $arguments -WorkingDirectory $dir -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput "$logs\$name.log" -RedirectStandardError "$logs\$name.err.log"
}

function Wait-Service($name, $process, $url, $seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if ($process.HasExited) { break }
        try { return Invoke-RestMethod $url -TimeoutSec 5 } catch { Start-Sleep -Milliseconds 700 }
    }
    Get-Content "$logs\$name.err.log" -Tail 15 -ErrorAction SilentlyContinue | Write-Host
    throw "$name did not start. See $logs\$name.err.log"
}

try {
    if ($Stop) { Stop-Cove; exit 0 }

    # The settings below only affect this launcher and the services it starts.
    $env:COVE_MODEL_DIR = Join-Path $root 'models'
    $env:COVE_USER_DATA = Join-Path $env:APPDATA 'Cove'
    $env:COVE_USE_GPU   = '1'
    $env:PYTHONUTF8     = '1'
    $env:PYTHONFAULTHANDLER = '1'      # a crash of a native library leaves a trace in .logs
    Remove-Item Env:COVE_FORCE_CPU -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force $logs, $env:COVE_MODEL_DIR, $env:COVE_USER_DATA | Out-Null

    if (@(Get-CoveProcess).Count) { Say 'Cove is already running; restarting it.'; Stop-Cove; Start-Sleep 1 }

    if (-not $SetupOnly) {
        $busy = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
            Where-Object { $_.LocalPort -in 8000, 8001, $Port } | Sort-Object LocalPort -Unique)
        if ($busy.Count) {
            foreach ($b in $busy) {
                $owner = (Get-Process -Id $b.OwningProcess -ErrorAction SilentlyContinue).ProcessName
                Say "Port $($b.LocalPort) is in use by $owner (PID $($b.OwningProcess)). It was left alone." Yellow
            }
            throw 'Free the port(s) above and try again. The web page port can be changed with -Port.'
        }
    }

    if ($Setup -or $SetupOnly -or -not (Test-Path $marker)) { Install-Cove }

    # CUDA/cuDNN libraries live inside .venv, so they must be on PATH before Python starts.
    $env:PATH = "$site\nvidia\cu13\bin\x86_64;$site\nvidia\cudnn\bin;$capi;$(Split-Path $node);$env:PATH"

    $models = 'clip_b16_image.onnx', 'clip_b16_text.onnx', 'tokenizer.json', 'edgeface\edgeface_s_gamma_05.onnx'
    if ($models | Where-Object { -not (Test-Path (Join-Path $env:COVE_MODEL_DIR $_)) }) {
        Say 'Downloading missing AI models (about 600 MB in total)...'
        Invoke-Checked 'Model download' { & $py (Join-Path $root 'cove\pipeline\download_models.py') }
    }
    if ($SetupOnly) { exit 0 }

    Say 'Starting... (the first start benchmarks the GPU and can take a few minutes)'
    $web = Start-CoveService 'frontend' $node "node_modules\vite\bin\vite.js --host 127.0.0.1 --port $Port --strictPort" "$root\frontend"
    # cove-api goes first: it caches the hardware benchmark that video-api then reuses.
    $api = Start-CoveService 'cove-api' $py '..\cove\pipeline\keep_running.py cove-api -m uvicorn api.server:app --host 127.0.0.1 --port 8000' "$root\cove"
    $health = Wait-Service 'cove-api' $api 'http://127.0.0.1:8000/health' 360
    $video = Start-CoveService 'video-api' $py '..\cove\pipeline\keep_running.py video-api -m uvicorn api:app --host 127.0.0.1 --port 8001' "$root\videoModules"
    Wait-Service 'video-api' $video 'http://127.0.0.1:8001/openapi.json' 120 | Out-Null
    Wait-Service 'frontend' $web "http://127.0.0.1:$Port/" 30 | Out-Null

    if ($health.status -ne 'ok') { Say "cove-api reports '$($health.status)': some models did not load. See $logs\cove-api.err.log" Yellow }
    $runtime = (Invoke-RestMethod 'http://127.0.0.1:8000/hardware' -TimeoutSec 20).runtime.name
    if ($runtime -like 'nvidia-*') { Say "GPU active ($runtime)." Green }
    else { Say "NOT using the NVIDIA GPU (runtime: $runtime). See $logs\cove-api.err.log" Yellow }

    Say "Cove is running at http://127.0.0.1:$Port" Green
    Say 'It keeps running after this window closes. To stop it: start-gpu.bat -Stop'
    if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$Port" }
    exit 0
} catch {
    Write-Host "[Cove] ERROR: $($_.Exception.Message)" -ForegroundColor Red
    # Do not leave a half-started Cove behind.
    if ($web -or $api -or $video) { Stop-Cove }
    exit 1
}
