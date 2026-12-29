# Local scheduler · Stage 2

[中文](SCHEDULER.zh-CN.md) · Python 3.10+ standard library, Windows and Linux. One trusted operator, one supervisor per workspace. Only the included synthetic Python worker is registered in code. No network, process discovery, credentials, external agents or OS resource enforcement.

## Run the example

Start in the clean repository. Use a new private local sibling directory on a short path. Use python3 on Linux if needed. Keep source and runtime separate. The example below works in PowerShell and POSIX shells. Replace DIGEST with the last line from plan after inspecting the displayed jobs. Run again only to authorize a fresh execution.

```sh
python -B -m unittest discover -v
mkdir ../scheduler-demo
cd ../scheduler-demo
python -I -S -B ../Agent_Control_Room/scheduler.py init
python -I -S -B ../Agent_Control_Room/scheduler.py plan
python -I -S -B ../Agent_Control_Room/scheduler.py run DIGEST
```

Only run launches workers. init creates scheduler-home/jobs.json once. Edit only this file and repeat plan. Authorization binds the exact bytes by SHA-256, including whitespace. The digest detects changes and does not authenticate the author. Never pipe external data to run. Standard input is the operator console. EOF leaves the authorized batch running. Standard input is ASCII; overlong (>80 bytes, excluding newline), non-ASCII or malformed lines are rejected whole. Commands require a single space between verb and job ID.

alpha and beta occupy two slots for about eight seconds. Type `pause alpha`, wait for `alpha paused`, then `resume alpha`. Use `status` for live states. join requires both successful exits and report requires join. On another explicit run try `cancel beta` or `cancel join`. Descendants become blocked. beta rejects pause. Ctrl+C requests shutdown. The supervisor returns 0 for all successful, 1 for incomplete/failed or refused execution, 130 on handled interruption. Worker exits include 0 success, 7 fixture failure, 20 cooperative stop and 124 local deadline. Forced termination codes depend on platform.

Replace RUN with the first line from run, including run-. These commands can be used from another terminal in the same demo directory.

```sh
python -I -S -B ../Agent_Control_Room/scheduler.py status RUN
python -I -S -B ../Agent_Control_Room/scheduler.py log RUN alpha
python -B ../Agent_Control_Room/dashboard.py --once --input scheduler-home/RUN/project_status.json --output board.html
```

Open board.html locally. For v1 verification run the following from the demo directory, replacing HASH with the independent final digest printed by run.

```sh
cd scheduler-home
python -I -S -B -c "import sys,runpy;sys.path.insert(0,'../../Agent_Control_Room');runpy.run_module('evidence',run_name='__main__')" --store RUN verify --bundle HASH
```

## Registration and control

UTF-8 JSON up to 16384 bytes. Use the exact keys in scheduler.example.json. concurrency 1–4, budget 1–16, jobs 1–12. Lowercase IDs match [a-z][a-z0-9_-]{0,23} excluding device names. needs is a unique list of IDs in an acyclic graph. Each job reserves units from 1 through budget even while paused or uncertain. First fit in file order, no backfill beyond either limit. These are declared units only. No CPU, memory or cross-workspace guarantees.

Only adapter synthetic is accepted. argv is two integers [steps, exit], steps 1–300 at 0.1 seconds each, exit 0 or 7. timeout is 1–30 wall seconds including pauses, checked by monotonic polling. Stop and I/O may add latency. resume must be boolean. For true, up to four pause/resume cycles use unique per-cycle request and acknowledgement directories. A checkpoint follows a completed step or precedes the first. No acknowledgement within two seconds leaves control unknown, reserving capacity until cancel or exit. Resume continues the same child only. The child has its own timeout plus two seconds from worker startup. No subprocess trees. A stop token gets 350 ms grace before kill and wait on the owned Popen object only. No stored PID authority. stdout is bounded by fixture design, stderr discarded. No arbitrary executable, argument strings or inherited application environment.

The future read-only adapter boundary is an observation mapped to v1 fields (producer, run_id, observed_at, status, optional progress and original TTL). No launch or control channel exists for Dot, Grok, Codex or Gemini. External JSON and heartbeats never enter dispatch.

## Evidence and recovery

Each fresh run directory is its own v1 store. data_version records the manifest digest. Events reflect supervisor observations, never invented progress. Queued and confirmed paused map to waiting, pausing to running, resuming to unknown, cancellation and dependency blocks to stopped, timeout to failed. See conclusion or failure_reason for detail and exit codes. Events are emitted on transitions only. Active reports expire after 30 seconds without a new observation, including long queues. Reloading never renews them. Offline status conservatively reports all unconfirmed active states as unknown immediately. The saved dashboard projection retains the last observation until TTL expiry. No state adoption, retries or automatic restart.

Use private local storage with exclusive ownership and trusted Python, source, parent paths and Windows ACLs. On POSIX scheduler-home must be owner-only and jobs.json owner-controlled. No shared writers, mounts, path swaps, hostile same-user processes or redirected console inputs. Link checks cannot secure a compromised parent. The CLI is the authorization boundary. Python imports are trusted internal code. Do not publish runtime directories.

On a crash the child may outlive its supervisor. Confirm that the operator session ended and wait for worker expiry before starting another batch. Preserve evidence and check independently recorded hashes. Remove only the empty stale scheduler-home/supervisor.lock after establishing no writer remains, or use a fresh private workspace. Leave old stores intact. See EVIDENCE.md for torn writes and writer.lock. Files are replaced individually, with no cross-file transaction or power-loss guarantee. A new run always requires explicit authorization and generates a new random ID.
