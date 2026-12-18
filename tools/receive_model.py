"""Pipe a known model download into the managed spool without buffering the full model."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app/backend'))
import model_parts  # noqa: E402

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='从标准输入接收模型，校验 SHA-256 后发布并清理已核实的重复分片')
    parser.add_argument('name')
    parser.add_argument('sha256')
    args = parser.parse_args()
    print(json.dumps(model_parts.receive(args.name, args.sha256,
          iter(lambda: sys.stdin.buffer.read(64 * 1024 * 1024), b'')), ensure_ascii=False))
