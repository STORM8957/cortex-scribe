//! The Word link inside the app (no Node.js): a small https server on this computer only (127.0.0.1 and ::1,
//! port 3456) that
//! - serves the Cortex Scribe panel to Word (word-addin/ and src/48_wordsync.js, built into the app), and
//! - lets the panel connect over a WebSocket (wss://localhost:3456/link) and passes its messages to the app's page and
//!   back. The page keeps the linked documents and merges the changes (src/48b_wordhub.js, the same code the
//!   browser version's bridge, scripts/word-bridge.mjs, uses), so this side only carries messages.
//! Only Word panels may connect (their address is https://localhost:3456). Word loads add-ins only over https, so
//! the server needs a certificate for "localhost" that this computer trusts: the one `npm run word:setup` made
//! (~/.office-addin-dev-certs), or the one "Set up Word" makes (~/.cortex-scribe/word-link.pfx; see `setup`).
use native_tls::{Identity, TlsAcceptor, TlsStream};
use std::{
    collections::HashMap,
    io::{ErrorKind, Read, Write},
    net::{TcpListener, TcpStream},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc, Arc, Mutex,
    },
    thread,
    time::Duration,
};
use tungstenite::{protocol::Role, Message, WebSocket};

/// What the relay tells the page: a panel connected, sent a message, or left.
pub enum Event {
    Open { id: u64, origin: String },
    Text { id: u64, text: String },
    Close { id: u64 },
}
enum Out {
    Text(String),
    Close,
}
pub struct Relay {
    conns: Mutex<HashMap<u64, mpsc::Sender<Out>>>,
    pub port: u16,
    pub cert_from: String,
}
impl Relay {
    pub fn send(&self, id: u64, text: String) -> bool {
        self.conns.lock().ok().and_then(|c| c.get(&id).map(|s| s.send(Out::Text(text)).is_ok())).unwrap_or(false)
    }
    pub fn close(&self, id: u64) {
        if let Ok(c) = self.conns.lock() {
            if let Some(s) = c.get(&id) {
                let _ = s.send(Out::Close);
            }
        }
    }
}

/// The panel's files, built into the app.
const FILES: &[(&str, &str, &[u8])] = &[
    ("taskpane.html", "text/html; charset=utf-8", include_bytes!("../../word-addin/taskpane.html")),
    ("taskpane.js", "text/javascript; charset=utf-8", include_bytes!("../../word-addin/taskpane.js")),
    ("commands.html", "text/html; charset=utf-8", include_bytes!("../../word-addin/commands.html")),
    ("sync-core.js", "text/javascript; charset=utf-8", include_bytes!("../../src/48_wordsync.js")),
    ("manifest.xml", "text/xml; charset=utf-8", include_bytes!("../../word-addin/manifest.xml")),
    ("icon-16.png", "image/png", include_bytes!("../../word-addin/icon-16.png")),
    ("icon-32.png", "image/png", include_bytes!("../../word-addin/icon-32.png")),
    ("icon-64.png", "image/png", include_bytes!("../../word-addin/icon-64.png")),
    ("icon-80.png", "image/png", include_bytes!("../../word-addin/icon-80.png")),
];
pub const MANIFEST: &[u8] = include_bytes!("../../word-addin/manifest.xml");
pub const ADDIN_ID: &str = "f8b0aeb2-85d3-49a7-abb3-4326d9bd057d";

/// Starts the relay. `on_event` gets every panel's messages (it runs on the relay's threads).
pub fn start(port: u16, identity: Identity, cert_from: String, on_event: Arc<dyn Fn(Event) + Send + Sync>) -> Result<Arc<Relay>, String> {
    let acceptor = Arc::new(TlsAcceptor::new(identity).map_err(|e| format!("the certificate can't be used: {e}"))?);
    let first = TcpListener::bind(("127.0.0.1", port)).map_err(|e| {
        if e.kind() == ErrorKind::AddrInUse {
            format!("Port {port} is already in use (is the Word link already running, e.g. with npm run word?)")
        } else {
            e.to_string()
        }
    })?;
    let mut listeners = vec![first];
    if let Ok(l6) = TcpListener::bind(("::1", port)) {
        listeners.push(l6); // Word may reach "localhost" over IPv6 first
    }
    let relay = Arc::new(Relay { conns: Mutex::new(HashMap::new()), port, cert_from });
    let next = Arc::new(AtomicU64::new(1));
    for listener in listeners {
        let (acceptor, relay, next, on_event) = (acceptor.clone(), relay.clone(), next.clone(), on_event.clone());
        thread::spawn(move || {
            for tcp in listener.incoming().flatten() {
                let (acceptor, relay, on_event, id) = (acceptor.clone(), relay.clone(), on_event.clone(), next.fetch_add(1, Ordering::Relaxed));
                thread::spawn(move || {
                    let _ = handle(tcp, &acceptor, &relay, &on_event, id);
                });
            }
        });
    }
    Ok(relay)
}

fn allowed(origin: &str, port: u16) -> bool {
    origin == format!("https://localhost:{port}") || origin == format!("https://127.0.0.1:{port}")
}

fn handle(tcp: TcpStream, acceptor: &TlsAcceptor, relay: &Relay, on_event: &Arc<dyn Fn(Event) + Send + Sync>, id: u64) -> std::io::Result<()> {
    tcp.set_read_timeout(Some(Duration::from_secs(10)))?;
    let mut tls = match acceptor.accept(tcp) {
        Ok(s) => s,
        Err(_) => return Ok(()), // not a secure connection, or the browser doesn't trust the certificate
    };
    // the request head
    let mut req = Vec::new();
    let mut tmp = [0u8; 4096];
    let end = loop {
        if let Some(p) = req.windows(4).position(|w| w == b"\r\n\r\n") {
            break p + 4;
        }
        if req.len() > 32768 {
            return Ok(());
        }
        let k = tls.read(&mut tmp)?;
        if k == 0 {
            return Ok(());
        }
        req.extend_from_slice(&tmp[..k]);
    };
    let head = String::from_utf8_lossy(&req[..end]).to_string();
    let mut lines = head.split("\r\n");
    let path = lines.next().unwrap_or("").split_whitespace().nth(1).unwrap_or("/").to_string();
    let mut hdr = HashMap::new();
    for l in lines {
        if let Some((k, v)) = l.split_once(':') {
            hdr.insert(k.trim().to_ascii_lowercase(), v.trim().to_string());
        }
    }
    let path_only = path.split('?').next().unwrap_or("/").to_string();
    if hdr.get("upgrade").map(|u| u.eq_ignore_ascii_case("websocket")).unwrap_or(false) {
        let origin = hdr.get("origin").cloned().unwrap_or_default();
        let key = hdr.get("sec-websocket-key").cloned().unwrap_or_default();
        if path_only != "/link" || !allowed(&origin, relay.port) || key.is_empty() {
            tls.write_all(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")?;
            return Ok(());
        }
        let accept = tungstenite::handshake::derive_accept_key(key.as_bytes());
        write!(tls, "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n")?;
        tls.flush()?;
        return socket(tls, req[end..].to_vec(), relay, on_event, id, origin);
    }
    serve(&mut tls, &path_only)
}

fn serve(tls: &mut TlsStream<TcpStream>, path: &str) -> std::io::Result<()> {
    if path == "/" || path == "/word" || path == "/word/" {
        tls.write_all(b"HTTP/1.1 302 Found\r\nLocation: /word/taskpane.html\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")?;
        return tls.flush();
    }
    let name = path.strip_prefix("/word/").unwrap_or("");
    match FILES.iter().find(|(n, _, _)| *n == name) {
        Some((_, ctype, body)) => {
            write!(tls, "HTTP/1.1 200 OK\r\nContent-Type: {ctype}\r\nContent-Length: {}\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n", body.len())?;
            tls.write_all(body)?;
        }
        None => tls.write_all(b"HTTP/1.1 404 Not Found\r\nContent-Type: text/plain\r\nContent-Length: 9\r\nConnection: close\r\n\r\nNot found")?,
    }
    tls.flush()
}

fn socket(tls: TlsStream<TcpStream>, extra: Vec<u8>, relay: &Relay, on_event: &Arc<dyn Fn(Event) + Send + Sync>, id: u64, origin: String) -> std::io::Result<()> {
    tls.get_ref().set_read_timeout(Some(Duration::from_millis(40)))?;
    let mut cfg = tungstenite::protocol::WebSocketConfig::default();
    cfg.max_message_size = Some(16 << 20);
    cfg.max_frame_size = Some(16 << 20);
    let mut ws = WebSocket::from_partially_read(tls, extra, Role::Server, Some(cfg));
    let (tx, rx) = mpsc::channel::<Out>();
    if let Ok(mut c) = relay.conns.lock() {
        c.insert(id, tx);
    }
    on_event(Event::Open { id, origin });
    'outer: loop {
        match ws.read() {
            Ok(Message::Text(t)) => on_event(Event::Text { id, text: t.to_string() }),
            Ok(Message::Close(_)) => break,
            Ok(_) => {}
            Err(tungstenite::Error::Io(e)) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => {}
            Err(_) => break,
        }
        while let Ok(out) = rx.try_recv() {
            match out {
                Out::Text(t) => {
                    if ws.send(Message::Text(t.into())).is_err() {
                        break 'outer;
                    }
                }
                Out::Close => {
                    let _ = ws.close(None);
                    let _ = ws.flush();
                    break 'outer;
                }
            }
        }
    }
    if let Ok(mut c) = relay.conns.lock() {
        c.remove(&id);
    }
    on_event(Event::Close { id });
    Ok(())
}

// ---------------------------------------------------------------- the certificate
/// Where the app keeps its own Word link files (certificate, manifest): ~/.cortex-scribe
pub fn own_dir(home: &Path) -> PathBuf {
    home.join(".cortex-scribe")
}

/// The certificate the relay uses, and where it came from: CS_WORD_CERT / CS_WORD_KEY (PEM, for the tests), the one
/// from `npm run word:setup` (office-addin-dev-certs), or the one "Set up Word" made.
pub fn identity(home: &Path) -> Result<(Identity, String), String> {
    if let (Ok(c), Ok(k)) = (std::env::var("CS_WORD_CERT"), std::env::var("CS_WORD_KEY")) {
        return pem_identity(Path::new(&c), Path::new(&k)).map(|i| (i, "CS_WORD_CERT".into()));
    }
    let dev = home.join(".office-addin-dev-certs");
    if dev.join("localhost.crt").exists() && dev.join("localhost.key").exists() {
        if let Ok(i) = pem_identity(&dev.join("localhost.crt"), &dev.join("localhost.key")) {
            return Ok((i, "office-addin-dev-certs".into()));
        }
    }
    let own = own_dir(home);
    let (pfx, pw) = (own.join("word-link.pfx"), own.join("word-link.pw"));
    if pfx.exists() {
        let bytes = std::fs::read(&pfx).map_err(|e| e.to_string())?;
        let pass = std::fs::read_to_string(&pw).unwrap_or_default();
        return Identity::from_pkcs12(&bytes, pass.trim()).map(|i| (i, "Set up Word".into())).map_err(|e| format!("the Word link certificate can't be read ({e}): press Set up Word again"));
    }
    if own.join("word-link.crt").exists() && own.join("word-link.key").exists() {
        return pem_identity(&own.join("word-link.crt"), &own.join("word-link.key")).map(|i| (i, "Set up Word".into()));
    }
    Err("nocert".into())
}

fn pem_identity(cert: &Path, key: &Path) -> Result<Identity, String> {
    let c = std::fs::read(cert).map_err(|e| e.to_string())?;
    let k = std::fs::read_to_string(key).map_err(|e| e.to_string())?;
    let k = if k.contains("BEGIN RSA PRIVATE KEY") { pkcs1_to_pkcs8_pem(&k).ok_or("the certificate's key can't be read")? } else { k };
    Identity::from_pkcs8(&c, k.as_bytes()).map_err(|e| format!("the certificate can't be used: {e}"))
}

/// A PKCS#1 RSA key ("BEGIN RSA PRIVATE KEY", as office-addin-dev-certs writes it) as PKCS#8 ("BEGIN PRIVATE KEY",
/// which the system's encryption expects): the same key inside a PrivateKeyInfo with the rsaEncryption algorithm.
pub fn pkcs1_to_pkcs8_pem(pem: &str) -> Option<String> {
    let b64: String = pem.lines().filter(|l| !l.starts_with("-----")).collect::<Vec<_>>().join("");
    let der = b64_decode(&b64)?;
    let mut body = vec![0x02, 0x01, 0x00, 0x30, 0x0d, 0x06, 0x09, 0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x01, 0x01, 0x05, 0x00, 0x04];
    body.extend(der_len(der.len()));
    body.extend(der);
    let mut out = vec![0x30];
    out.extend(der_len(body.len()));
    out.extend(body);
    let text = b64_encode(&out);
    let lines: Vec<String> = text.as_bytes().chunks(64).map(|c| String::from_utf8_lossy(c).to_string()).collect();
    Some(format!("-----BEGIN PRIVATE KEY-----\n{}\n-----END PRIVATE KEY-----\n", lines.join("\n")))
}
fn der_len(n: usize) -> Vec<u8> {
    if n < 128 {
        vec![n as u8]
    } else if n < 256 {
        vec![0x81, n as u8]
    } else if n < 65536 {
        vec![0x82, (n >> 8) as u8, n as u8]
    } else {
        vec![0x83, (n >> 16) as u8, (n >> 8) as u8, n as u8]
    }
}
const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
fn b64_decode(s: &str) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    let (mut acc, mut bits) = (0u32, 0u32);
    for c in s.bytes() {
        if c == b'=' || c.is_ascii_whitespace() {
            continue;
        }
        let v = B64.iter().position(|&b| b == c)? as u32;
        acc = (acc << 6) | v;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((acc >> bits) as u8);
            acc &= (1 << bits) - 1;
        }
    }
    Some(out)
}
fn b64_encode(d: &[u8]) -> String {
    let mut out = String::new();
    for ch in d.chunks(3) {
        let n = (ch[0] as u32) << 16 | (*ch.get(1).unwrap_or(&0) as u32) << 8 | *ch.get(2).unwrap_or(&0) as u32;
        for i in 0..4 {
            if i <= ch.len() {
                out.push(B64[((n >> (18 - 6 * i)) & 63) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

// ---------------------------------------------------------------- Set up Word
/// What "Set up Word" did: each step with whether it worked.
#[derive(serde::Serialize, Default)]
pub struct Setup {
    pub ok: bool,
    pub cert: bool,
    pub button: bool,
    pub detail: String,
}

/// Is the Cortex Scribe button registered for Word, and is there a certificate?
pub fn status(home: &Path) -> (bool, bool) {
    let cert = identity(home).is_ok();
    #[cfg(windows)]
    let button = std::process::Command::new("reg")
        .args(["query", r"HKCU\Software\Microsoft\Office\16.0\WEF\Developer", "/v", ADDIN_ID])
        .creation_flags_no_window()
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false);
    #[cfg(target_os = "macos")]
    let button = mac_wef(home).join("cortex-scribe-manifest.xml").exists();
    #[cfg(not(any(windows, target_os = "macos")))]
    let button = false;
    (cert, button)
}

#[cfg(target_os = "macos")]
fn mac_wef(home: &Path) -> PathBuf {
    home.join("Library/Containers/com.microsoft.Word/Data/Documents/wef")
}

#[cfg(windows)]
trait NoWindow {
    fn creation_flags_no_window(&mut self) -> &mut Self;
}
#[cfg(windows)]
impl NoWindow for std::process::Command {
    fn creation_flags_no_window(&mut self) -> &mut Self {
        use std::os::windows::process::CommandExt;
        self.creation_flags(0x0800_0000) // CREATE_NO_WINDOW: no black console window
    }
}

/// Makes a certificate for "localhost" (unless one is there), asks the computer to trust it (Windows shows its own
/// question once), and puts the Cortex Scribe button into Word. Word has to be restarted afterwards.
pub fn setup(home: &Path) -> Setup {
    let mut s = Setup::default();
    let dir = own_dir(home);
    if let Err(e) = std::fs::create_dir_all(&dir) {
        s.detail = format!("Couldn't make the folder {}: {e}", dir.display());
        return s;
    }
    // 1. the certificate
    s.cert = identity(home).is_ok();
    if !s.cert {
        match make_cert(&dir) {
            Ok(()) => s.cert = identity(home).is_ok(),
            Err(e) => {
                s.detail = e;
                return s;
            }
        }
        if !s.cert {
            s.detail = "The certificate was made but can't be read.".into();
            return s;
        }
    }
    // 2. the button in Word
    match add_button(home, &dir) {
        Ok(()) => s.button = true,
        Err(e) => {
            s.detail = e;
            return s;
        }
    }
    s.ok = true;
    s
}

#[cfg(windows)]
fn make_cert(dir: &Path) -> Result<(), String> {
    let pw: String = {
        let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(7);
        format!("cs{:x}{:x}", t, std::process::id())
    };
    std::fs::write(dir.join("word-link.pw"), &pw).map_err(|e| e.to_string())?;
    let d = dir.display().to_string().replace('\'', "''");
    // made with Windows' own tools; importing it into "Trusted Root" makes Windows ask once (Yes = trust it)
    let script = format!(
        "$ErrorActionPreference = 'Stop'\n\
         $c = New-SelfSignedCertificate -Subject 'CN=localhost' -DnsName 'localhost' -CertStoreLocation 'Cert:\\CurrentUser\\My' -FriendlyName 'Cortex Scribe Word link' -NotAfter (Get-Date).AddYears(5) -KeyAlgorithm RSA -KeyLength 2048 -HashAlgorithm SHA256 -KeyExportPolicy Exportable -KeyUsage DigitalSignature,KeyEncipherment -TextExtension @('2.5.29.37={{text}}1.3.6.1.5.5.7.3.1')\n\
         $pw = ConvertTo-SecureString -String '{pw}' -Force -AsPlainText\n\
         Export-PfxCertificate -Cert $c -FilePath '{d}\\word-link.pfx' -Password $pw | Out-Null\n\
         Export-Certificate -Cert $c -FilePath '{d}\\word-link.cer' | Out-Null\n\
         Import-Certificate -FilePath '{d}\\word-link.cer' -CertStoreLocation 'Cert:\\CurrentUser\\Root' | Out-Null\n\
         Write-Output 'OK'\n"
    );
    let out = std::process::Command::new("powershell")
        .args(["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", &script])
        .creation_flags_no_window()
        .output()
        .map_err(|e| format!("Windows PowerShell couldn't be started: {e}"))?;
    let said = String::from_utf8_lossy(&out.stdout).to_string() + &String::from_utf8_lossy(&out.stderr);
    if out.status.success() && said.contains("OK") {
        return Ok(());
    }
    let _ = std::fs::remove_file(dir.join("word-link.pfx"));
    if said.to_lowercase().contains("cancel") {
        return Err("The certificate wasn't trusted (No was chosen). Press Set up Word again and choose Yes when Windows asks.".into());
    }
    Err(format!("The certificate couldn't be made: {}", said.trim().lines().last().unwrap_or("")))
}

#[cfg(not(windows))]
fn make_cert(dir: &Path) -> Result<(), String> {
    let conf = dir.join("word-link.cnf");
    std::fs::write(&conf, "[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n[dn]\nCN=localhost\n[v3]\nsubjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\nkeyUsage=digitalSignature,keyEncipherment\nbasicConstraints=CA:FALSE\n").map_err(|e| e.to_string())?;
    let (crt, key) = (dir.join("word-link.crt"), dir.join("word-link.key"));
    let out = std::process::Command::new("openssl")
        .args(["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1825", "-config"])
        .arg(&conf)
        .arg("-keyout")
        .arg(&key)
        .arg("-out")
        .arg(&crt)
        .output()
        .map_err(|e| format!("openssl couldn't be started: {e}"))?;
    if !out.status.success() {
        return Err(format!("The certificate couldn't be made: {}", String::from_utf8_lossy(&out.stderr).trim()));
    }
    #[cfg(target_os = "macos")]
    {
        // the Mac asks for the password once to trust it
        let kc = std::env::var("HOME").map(|h| format!("{h}/Library/Keychains/login.keychain-db")).unwrap_or_default();
        let t = std::process::Command::new("security").args(["add-trusted-cert", "-r", "trustRoot", "-k", &kc]).arg(&crt).output().map_err(|e| e.to_string())?;
        if !t.status.success() {
            return Err(format!("The certificate wasn't trusted: {}", String::from_utf8_lossy(&t.stderr).trim()));
        }
    }
    Ok(())
}

fn add_button(home: &Path, dir: &Path) -> Result<(), String> {
    #[cfg(windows)]
    {
        let manifest = dir.join("word-addin-manifest.xml");
        std::fs::write(&manifest, MANIFEST).map_err(|e| e.to_string())?;
        let out = std::process::Command::new("reg")
            .args(["add", r"HKCU\Software\Microsoft\Office\16.0\WEF\Developer", "/v", ADDIN_ID, "/t", "REG_SZ", "/d"])
            .arg(&manifest)
            .arg("/f")
            .creation_flags_no_window()
            .output()
            .map_err(|e| e.to_string())?;
        if !out.status.success() {
            return Err(format!("The button couldn't be added to Word: {}", String::from_utf8_lossy(&out.stderr).trim()));
        }
        let _ = home;
        return Ok(());
    }
    #[cfg(target_os = "macos")]
    {
        let wef = mac_wef(home);
        std::fs::create_dir_all(&wef).map_err(|e| e.to_string())?;
        std::fs::write(wef.join("cortex-scribe-manifest.xml"), MANIFEST).map_err(|e| e.to_string())?;
        let _ = dir;
        return Ok(());
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = (home, dir);
        Err("Word for the desktop isn't available on Linux. In Word on the web: Insert → Add-ins → Upload My Add-in → word-addin/manifest.xml.".into())
    }
}

/// Takes the Cortex Scribe button out of Word again (the certificate stays).
pub fn remove(home: &Path) -> Result<(), String> {
    #[cfg(windows)]
    {
        let _ = home;
        let _ = std::process::Command::new("reg").args(["delete", r"HKCU\Software\Microsoft\Office\16.0\WEF\Developer", "/v", ADDIN_ID, "/f"]).creation_flags_no_window().output();
        Ok(())
    }
    #[cfg(target_os = "macos")]
    {
        let _ = std::fs::remove_file(mac_wef(home).join("cortex-scribe-manifest.xml"));
        Ok(())
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = home;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};

    fn test_cert() -> (PathBuf, PathBuf) {
        let dir = std::env::temp_dir().join(format!("cs-wordrelay-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        // made the way "Set up Word" makes it on Linux and the Mac, then turned into PKCS#1 to try the conversion too
        make_cert(&dir).unwrap();
        (dir.join("word-link.crt"), dir.join("word-link.key"))
    }

    #[test]
    fn pkcs1_key_converts() {
        let (crt, key) = test_cert();
        let p1 = std::process::Command::new("openssl").args(["rsa", "-traditional", "-in"]).arg(&key).output().unwrap();
        let p1 = String::from_utf8(p1.stdout).unwrap();
        assert!(p1.contains("BEGIN RSA PRIVATE KEY"));
        let p8 = pkcs1_to_pkcs8_pem(&p1).unwrap();
        let k8 = std::fs::read_to_string(&key).unwrap();
        let norm = |s: &str| s.lines().filter(|l| !l.starts_with("-----")).collect::<String>();
        assert_eq!(norm(&p8), norm(&k8), "the converted key is the same PKCS#8 key openssl wrote");
        assert!(Identity::from_pkcs8(&std::fs::read(&crt).unwrap(), p8.as_bytes()).is_ok());
    }

    #[test]
    fn serves_the_panel_and_relays_messages() {
        let (crt, key) = test_cert();
        let ident = pem_identity(&crt, &key).unwrap();
        let (tx, rx) = mpsc::channel::<String>();
        let tx = Mutex::new(tx);
        let port = 3700 + (std::process::id() % 200) as u16;
        let relay = start(port, ident, "test".into(), Arc::new(move |e: Event| {
            let s = match e {
                Event::Open { id, origin } => format!("open {id} {origin}"),
                Event::Text { id, text } => format!("text {id} {text}"),
                Event::Close { id } => format!("close {id}"),
            };
            let _ = tx.lock().unwrap().send(s);
        }))
        .unwrap();
        let conn = || {
            let c = native_tls::TlsConnector::builder().danger_accept_invalid_certs(true).build().unwrap();
            c.connect("localhost", TcpStream::connect(("127.0.0.1", port)).unwrap()).unwrap()
        };
        // a panel file
        let mut s = conn();
        s.write_all(b"GET /word/taskpane.js HTTP/1.1\r\nHost: localhost\r\n\r\n").unwrap();
        let mut got = Vec::new();
        let _ = s.read_to_end(&mut got);
        let text = String::from_utf8_lossy(&got);
        assert!(text.starts_with("HTTP/1.1 200"), "{text}");
        assert!(got.ends_with(include_bytes!("../../word-addin/taskpane.js")));
        // a web page from elsewhere is refused
        let mut s = conn();
        s.write_all(b"GET /link HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\nOrigin: https://evil.example\r\n\r\n").unwrap();
        let mut got = Vec::new();
        let _ = s.read_to_end(&mut got);
        assert!(String::from_utf8_lossy(&got).starts_with("HTTP/1.1 403"));
        // the Word panel: hello goes to the page, the page's answer comes back
        let req = tungstenite::handshake::client::Request::builder()
            .uri(format!("wss://localhost:{port}/link"))
            .header("Host", "localhost")
            .header("Origin", format!("https://localhost:{port}"))
            .header("Connection", "Upgrade")
            .header("Upgrade", "websocket")
            .header("Sec-WebSocket-Version", "13")
            .header("Sec-WebSocket-Key", tungstenite::handshake::client::generate_key())
            .body(())
            .unwrap();
        let (mut ws, _) = tungstenite::client(req, conn()).unwrap();
        let open = rx.recv_timeout(Duration::from_secs(5)).unwrap();
        assert!(open.starts_with("open ") && open.ends_with(&format!("https://localhost:{port}")), "{open}");
        let id: u64 = open.split(' ').nth(1).unwrap().parse().unwrap();
        ws.send(Message::Text(r#"{"type":"hello","role":"word"}"#.into())).unwrap();
        assert_eq!(rx.recv_timeout(Duration::from_secs(5)).unwrap(), format!(r#"text {id} {{"type":"hello","role":"word"}}"#));
        assert!(relay.send(id, r#"{"type":"status"}"#.into()));
        assert_eq!(ws.read().unwrap().to_text().unwrap(), r#"{"type":"status"}"#);
        // a big document goes through in one piece
        let big = format!(r#"{{"type":"push","doc":"{}"}}"#, "x".repeat(3 << 20));
        ws.send(Message::Text(big.clone().into())).unwrap();
        assert_eq!(rx.recv_timeout(Duration::from_secs(10)).unwrap(), format!("text {id} {big}"));
        relay.close(id);
        assert_eq!(rx.recv_timeout(Duration::from_secs(5)).unwrap(), format!("close {id}"));
    }
}
