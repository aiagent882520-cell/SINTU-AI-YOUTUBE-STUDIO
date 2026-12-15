# Background local AI server lifecycle

The foreground launcher remains available as before. To start the local Qwen2.5
llama.cpp server without occupying a Termux session, run:

```bash
bash scripts/manage_local_ai_termux.sh start
bash scripts/manage_local_ai_termux.sh status
```

The server remains bound to `127.0.0.1`. Use the returned shell prompt to run
SINTU API commands or start the FastAPI application.

- `start`: start once; reuse an already-running managed server.
- `status`: check the local health endpoint.
- `stop`: gracefully stop only a process whose PID and command line match the
  expected loopback llama-server.
- `restart`: stop the verified server, then start it again.

The PID and log are stored in `$HOME/.sintu/` with restrictive permissions.
An occupied port or mismatched PID is treated as an error; unrelated processes
are never killed. The original foreground launcher is unchanged.
