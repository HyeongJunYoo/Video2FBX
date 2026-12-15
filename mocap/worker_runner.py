"""Run a module/script under a job lock before importing heavyweight dependencies."""
import argparse
from pathlib import Path
import runpy
import sys
from .worker_runtime import run_worker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', required=True, type=Path)
    parser.add_argument('--stage', required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command and command[0] == '--': command = command[1:]
    if command and command[0] == '-u': command = command[1:]
    def execute():
        if command[0] == '-m':
            sys.argv = [command[1], *command[2:]]
            runpy.run_module(command[1], run_name='__main__')
        else:
            sys.argv = command
            runpy.run_path(command[0], run_name='__main__')
    return run_worker(args.job, args.stage, execute, run_id=args.run_id)


if __name__ == '__main__': sys.exit(main())
