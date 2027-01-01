//! mpv's log, for `MOTE_MPV_LOG`. Mote prints it, not mpv: mpv's own output
//! has the Jellyfin token in it, in the header mpv is given and sends, and in
//! the addresses Jellyfin has for external subtitles.

use super::*;
use std::io::Write;

/// What a secret comes after: `Token="…"` in Jellyfin's header, and `ApiKey=…`
/// or `api_key=…` in its addresses
const SECRET_NAMES: [&str; 2] = ["token=", "key="];
/// Everything after this is secret, whatever the kind of sign-in
const SECRET_HEADER: &str = "authorization:";
const REDACTED: &str = "[redacted]";

/// A second client of an `Mpv`, which only gets its log
struct Log(*mut MpvHandle);

// SAFETY: mpv's clients work from any thread, and only the one that prints
// the log uses this one
unsafe impl Send for Log {}

impl Mpv {
    /// Print mpv's log, as much of it as its `msg-level` says, without the
    /// sign-ins in it
    pub fn print_log(&self) -> Result<(), String> {
        self.read_log(|line| {
            // Nowhere to say that there's nowhere to print
            let _ = std::io::stdout().write_all(line.as_bytes());
        })
    }

    /// Call `print` with each line, on a thread of its own: what mpv said last
    /// is out when Mote hangs or crashes. It ends with the `Mpv`, which waits
    /// for it.
    fn read_log(&self, print: impl FnMut(&str) + Send + 'static) -> Result<(), String> {
        let handle = unsafe { mpv_create_client(self.handle, c"log".as_ptr()) };
        if handle.is_null() {
            return Err("mpv_create_client failed".into());
        }
        let log = Log(handle);
        // The level of `msg-level`, and what was said before this too
        check(
            unsafe { mpv_request_log_messages(handle, c"terminal-default".as_ptr()) },
            "mpv's log",
        )?;
        std::thread::spawn(move || log.read(print));
        Ok(())
    }
}

impl Log {
    fn read(self, mut print: impl FnMut(&str)) {
        let mut closing = false;
        loop {
            // Once mpv is closing, only what's left of the log
            let timeout = if closing { 0.0 } else { -1.0 };
            let ev = unsafe { &*mpv_wait_event(self.0, timeout) };
            match ev.event_id {
                EVENT_LOG_MESSAGE => {
                    let message = unsafe { &*(ev.data as *const RawEventLogMessage) };
                    let text = |s| unsafe { CStr::from_ptr(s) }.to_string_lossy();
                    print(&line(
                        &text(message.prefix),
                        message.log_level,
                        &text(message.text),
                    ));
                }
                EVENT_NONE | EVENT_SHUTDOWN if closing => return,
                EVENT_SHUTDOWN => closing = true,
                _ => {}
            }
        }
    }
}

impl Drop for Log {
    fn drop(&mut self) {
        unsafe { mpv_destroy(self.0) };
    }
}

/// A line of the log as mpv prints it: the player's own messages have no
/// prefix, unless they're for debugging
fn line(prefix: &str, level: c_int, text: &str) -> String {
    let text = redact(text);
    if prefix == "cplayer" && level <= LOG_LEVEL_INFO {
        text
    } else {
        format!("[{prefix}] {text}")
    }
}

/// `text` without its secrets. It rather takes too much than too little.
fn redact(text: &str) -> String {
    // As long as `text`, so what's found in it is at the same place in both
    let lower = text.to_ascii_lowercase();
    let end = lower.find(SECRET_HEADER).map(|i| i + SECRET_HEADER.len());
    let (shown, header) = text.split_at(end.unwrap_or(text.len()));
    let mut redacted = String::with_capacity(text.len());
    let mut at = 0;
    while let Some(name_end) = SECRET_NAMES
        .iter()
        .filter_map(|name| Some(at + lower[at..shown.len()].find(name)? + name.len()))
        .min()
    {
        // mpv escapes the quotes of a value it quotes
        let value = shown[name_end..].trim_start_matches(['\\', '"', '\'']);
        let start = shown.len() - value.len();
        let secret = value
            .find(|c: char| c.is_whitespace() || matches!(c, '\\' | '"' | '\'' | '&'))
            .unwrap_or(value.len());
        redacted.push_str(&shown[at..start]);
        redacted.push_str(REDACTED);
        at = start + secret;
    }
    redacted.push_str(&shown[at..]);
    if !header.is_empty() {
        redacted.push(' ');
        redacted.push_str(REDACTED);
        if header.ends_with('\n') {
            redacted.push('\n');
        }
    }
    redacted
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Read;
    use std::net::TcpListener;
    use std::sync::mpsc;
    use std::time::Duration;

    const TOKEN: &str = "0123456789abcdef-not-a-token";

    #[test]
    fn secrets_are_taken_out_of_the_log() {
        for (said, printed) in [
            (
                // As mpv says it when the header is set
                format!(
                    r#"Set property: http-header-fields="Authorization: MediaBrowser Token=\"{TOKEN}\"" -> 1"#
                ),
                r#"Set property: http-header-fields="Authorization: [redacted]"#,
            ),
            (
                format!("authorization: Basic {TOKEN}\r\n"),
                "authorization: [redacted]\n",
            ),
            (
                format!(r#"MediaBrowser Client="Mote", Token="{TOKEN}", Version="1""#),
                r#"MediaBrowser Client="Mote", Token="[redacted]", Version="1""#,
            ),
            (
                format!("● Subs  --sid=1  'Stream.srt?ApiKey={TOKEN}' (subrip) [external]\n"),
                "● Subs  --sid=1  'Stream.srt?ApiKey=[redacted]' (subrip) [external]\n",
            ),
            (
                format!("Opening http://tv/a.srt?api_key={TOKEN}&b=1, then ?ApiKey={TOKEN}"),
                "Opening http://tv/a.srt?api_key=[redacted]&b=1, then ?ApiKey=[redacted]",
            ),
        ] {
            assert_eq!(redact(&said), printed);
        }
        let plain = "Using hardware decoding (vaapi). Дорожка 1\n";
        assert_eq!(redact(plain), plain);
    }

    #[test]
    fn lines_look_like_mpvs() {
        assert_eq!(
            line("cplayer", LOG_LEVEL_INFO, "VO: [libmpv]\n"),
            "VO: [libmpv]\n"
        );
        assert_eq!(line("cplayer", 50, "Waiting\n"), "[cplayer] Waiting\n");
        assert_eq!(line("ffmpeg", 30, "Late\n"), "[ffmpeg] Late\n");
    }

    /// Plays from a server with libmpv saying all it can, also to a file as an
    /// mpv.conf can ask for
    #[test]
    fn mpv_never_logs_the_token() {
        let file = std::env::temp_dir().join(format!("mote-mpv-log-{}", std::process::id()));
        let mut mpv = Mpv::new(&[
            ("config", "no"),
            ("vo", "null"),
            ("ao", "null"),
            ("idle", "yes"),
            ("terminal", "yes"),
            ("log-file", file.to_str().unwrap()),
        ])
        .unwrap();
        assert_eq!(mpv.get("terminal").as_deref(), Some("no"));
        mpv.set("msg-level", "all=trace").unwrap();
        let (line_tx, lines) = mpsc::channel();
        mpv.read_log(move |line| line_tx.send(line.to_string()).unwrap())
            .unwrap();
        let (wake_tx, wake) = mpsc::channel();
        mpv.set_wakeup(Some(Box::new(move || {
            let _ = wake_tx.send(());
        })));

        // Answers one request, with an error, and returns what was asked
        let server = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = server.local_addr().unwrap();
        let server = std::thread::spawn(move || {
            let (mut stream, _) = server.accept().unwrap();
            let (mut request, mut part) = (Vec::new(), [0; 1024]);
            while !request.ends_with(b"\r\n\r\n") {
                let read = stream.read(&mut part).unwrap();
                assert_ne!(read, 0);
                request.extend_from_slice(&part[..read]);
            }
            let answer =
                b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
            stream.write_all(answer).unwrap();
            String::from_utf8(request).unwrap()
        });
        mpv.set(
            "http-header-fields",
            &format!(r#"Authorization: MediaBrowser Token="{TOKEN}""#),
        )
        .unwrap();
        mpv.command(&[
            "loadfile",
            &format!("http://{address}/a.mkv?ApiKey={TOKEN}"),
        ])
        .unwrap();
        loop {
            match mpv.next_event() {
                Some(Event::EndFile { .. }) => break,
                Some(_) => {}
                None => wake.recv_timeout(Duration::from_secs(30)).unwrap(),
            }
        }
        // Ends the log too
        drop(mpv);
        assert!(server.join().unwrap().contains(TOKEN));
        let log: String = lines.iter().collect();
        let own_log = std::fs::read_to_string(&file).unwrap();
        std::fs::remove_file(&file).unwrap();

        assert!(log.contains(r#"Set property: http-header-fields="Authorization: [redacted]"#));
        assert!(log.contains("a.mkv?ApiKey=[redacted]"));
        for log in [log, own_log] {
            let leak = log.lines().find(|line| line.contains(TOKEN));
            assert_eq!(leak, None);
        }
    }
}
