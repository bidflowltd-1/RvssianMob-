"""Windowless Windows entry point for automatic startup."""
import os
from pathlib import Path
import sys
import traceback


def main():
    root=Path(__file__).resolve().parent
    os.chdir(root)
    private=root/'private'
    private.mkdir(exist_ok=True)
    os.environ['AURUM_BACKGROUND']='1'
    original_stdout,original_stderr=sys.stdout,sys.stderr
    with (private/'background.log').open('a',encoding='utf8',buffering=1) as output:
        sys.stdout=sys.stderr=output
        try:
            import server
            server.main()
        except BaseException:
            traceback.print_exc()
            raise
        finally:
            sys.stdout,sys.stderr=original_stdout,original_stderr


if __name__=='__main__':
    main()
