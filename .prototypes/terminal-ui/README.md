# PROTOTYPE: terminal grayscale UI (throwaway)

Three terminal-style grayscale variants of the app shell + Command Center, switchable via `?variant=` (A, B, C; Z = current UI) on the existing `/` route. Dev builds only.

- A `tmux panes`: bordered panes, tmux status bar with numbered windows.
- B `REPL`: scrollback + `gtd>` prompt; other views open as a full-screen pager.
- C `htop / commander`: meter header, view list, event table + detail, F-key bar.

Only the shell and overview are redesigned. Other views are the existing components forced to grayscale/mono via `.legacy-gray`.

Run: backend (`.\run.ps1 -WebOnly`), then `bun run prototype` in `frontend/`.
