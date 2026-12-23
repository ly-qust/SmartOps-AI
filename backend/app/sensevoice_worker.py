"""单次本地听写进程。只从标准输入读取 PCM，不加载网络模型或上传语音。"""
import hashlib
from pathlib import Path
import sys

PRIVATE = Path(__file__).resolve().parents[2]/".local"
LIB = PRIVATE/"asr-lib"
MODEL = PRIVATE/"sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
FILES = {
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
}


def installed():
    return (LIB/"sherpa_onnx"/"__init__.py").is_file() and all((MODEL/name).is_file() for name in FILES)


def main():
    # 校验固定文件再交给原生推理库，不接受请求传入路径、模型名或参数。
    for name, expected in FILES.items():
        with (MODEL/name).open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=expected:
                return 1
    sys.path.insert(0,str(LIB))
    import numpy as np
    import sherpa_onnx

    raw=sys.stdin.buffer.read(384001)
    if not 4800<=len(raw)<=384000 or len(raw)%2:
        return 1
    recognizer=sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(MODEL/"model.int8.onnx"), tokens=str(MODEL/"tokens.txt"),
        num_threads=4,provider="cpu",language="zh",use_itn=False)
    stream=recognizer.create_stream()
    stream.accept_waveform(16000,np.frombuffer(raw,dtype="<i2").astype(np.float32)/32768.0)
    recognizer.decode_stream(stream)
    sys.stdout.buffer.write(stream.result.text.strip().encode("utf-8"))
    return 0


if __name__=="__main__":
    sys.exit(main())
