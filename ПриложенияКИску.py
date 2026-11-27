"""Точка входа: окно программы; с параметрами --project/--main/--selftest — командная строка."""
import multiprocessing
import os
import sys


def _main() -> int:
    multiprocessing.freeze_support()
    args = sys.argv[1:]
    console = os.path.basename(sys.executable).lower().startswith("приложениякиску-консоль") or any(
        a in ("--project", "--main", "--selftest", "-h", "--help") for a in args)
    if console:
        from prilozh.cli import run
        return run(args)
    from prilozh.gui.app import main
    return main(sys.argv)


if __name__ == "__main__":
    sys.exit(_main())
