# Review instructions

Mote signs in to people's own servers and drives mpv through raw C bindings,
so the worst bug here is one that leaks a sign-in or takes the window down
mid-video. Treat these as Important:

- Sign-ins: the Jellyfin token or Seerr's cookie in a log, an error, a toast,
  `--json` output or an address, or sent to any other server (TMDB's posters go
  through `images::set_public`, without it). What holds a sign-in
  (`Session`, `SeerrSession`, `AuthResult`, `QuickConnect`) has no `Debug`, so
  `{:?}` can't print it, and mpv's own output (`terminal`, `log-file`) stays
  off: `mpv/log.rs` prints its log without the token. Also `tls-verify` or
  ureq's certificate checks turned off, files in the config folder not written
  by `write_private`, and an update run before its checksum is checked.
- The main thread: a Jellyfin, Seerr, file or process call that can take long
  outside `ui::run`, `ui::run_result` or `gio::spawn_blocking`. Their `done` is
  back on the main thread. Two block on purpose: the last playback report when
  the window closes, and the commands `cli::print` answers without the app.
- mpv and OpenGL: a `Renderer` made, used or freed without the GLArea's context
  current, or still there when its `Mpv` goes. `Player` declares `mpv` before
  `renderer`, so dropping one without `shutdown` frees them in the wrong order.
  mpv's callbacks run on its threads: they only wake the main loop.
- Late replies: a `done` that acts on a page or an episode that was replaced
  meanwhile (`load_id` in the player), a `RefCell` still borrowed when a signal
  or callback borrows it again, and a handler that keeps its `Ctx` or `Player`
  alive where the code around it holds a `Weak`.
- Windows: Unix-only code or paths outside a Unix `cfg`, and changes to
  `cfg(windows)` code. CI on Linux compiles neither for Windows; only the
  Windows package job does.
- Silent breaks: settings, files or the command line (with its `--json` and
  completions) that change without a line in CHANGELOG.md. `settings()` falls
  back to the defaults when the file doesn't parse, so a field that changes
  type loses every setting. `subtitles_issue`'s message is read by programs.

How to report:

- A claim about behavior needs a file and a line as evidence.
- If a bug is part of a pattern, say so, so every case gets fixed.
- A visible change needs a word on what was tried. `tools/screenshot.sh` has no
  OpenGL, so it proves nothing about video.
- Skip what CI already checks: formatting, Clippy, the tests, the oldest
  supported Rust, file size and the repository invariants.
- Style, naming and functions the change takes past about 100 lines are a Nit.
  Report five of those at most.
