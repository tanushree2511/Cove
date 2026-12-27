# tests/test_engine.py
import pytest
import numpy as np
from unittest.mock import MagicMock, patch

# Mock the expensive ONNX Runtime so we don't need a GPU for logic tests
@patch('engines.ai_engine.FaceAnalysis')
def test_face_detection_logic(mock_face_analysis):
    from engines.ai_engine import AIEngine
    
    # Setup Mock
    mock_app = MagicMock()
    # Simulate detecting 1 upright face, and a recogniser that returns one embedding per crop
    points = np.array([[[30, 40], [70, 40], [50, 60], [35, 80], [65, 80]]], dtype='float32')
    mock_app.det_model.detect.return_value = (np.array([[10, 10, 100, 100, 0.9]], dtype='float32'), points)
    recognizer = MagicMock()
    recognizer.get_feat.side_effect = lambda crops: np.random.rand(len(crops), 512).astype('float32')
    mock_app.models = {"recognition": recognizer}
    
    mock_face_analysis.return_value = mock_app

    # Run Code
    with patch('engines.ai_engine.install_recognizer', return_value='buffalo_s'):
        engine = AIEngine()
    faces = engine.get_faces(np.zeros((320, 320, 3), dtype='uint8'))

    # Assertions
    assert len(faces) == 1
    assert faces[0].embedding.shape == (512,)