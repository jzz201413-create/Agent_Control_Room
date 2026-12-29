"""Bounded fixture. One tick is one safe checkpoint. No child processes."""
import os
import stat
import sys
import time
from pathlib import Path


def token(name):
    try:
        info = Path(name).lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
        raise ValueError("invalid token")
    return True


def main(steps, result, cooperative, limit):
    until = time.monotonic() + limit + 2
    cycle, done, paused = 1, 0, False
    print("started", flush=True)
    while done < steps:
        if time.monotonic() >= until:
            return 124
        if token("stop"):
            return 20
        if cooperative and not paused and token(f"pause-{cycle}"):
            paused = True
            print("checkpoint", done, flush=True)
            os.mkdir(f"paused-{cycle}")
        if paused and token(f"resume-{cycle}"):
            paused = False
            os.mkdir(f"resumed-{cycle}")
            cycle += 1
        time.sleep(0.1)
        if not paused:
            done += 1
            if done % 10 == 0 or done == steps:
                print("steps", done, flush=True)
    return result


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3] == "1", int(sys.argv[4])))
