import argparse
from importlib import import_module


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--cp", type=int, choices=range(1, 7))
    cp = parser.parse_args(argv).cp
    failed = False
    for i in [cp] if cp else range(1, 7):
        try:
            errors = import_module(f"tests.checkpoints.cp{i}").check()
        except Exception as exc:
            errors = [type(exc).__name__]
        failed |= bool(errors)
        print(f"CP{i}", "FAIL: " + ", ".join(errors) if errors else "PASS", flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
