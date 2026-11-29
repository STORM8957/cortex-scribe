//! The app's built-in Word link on its own, for trying it with a real browser or Word (tests/wordrelay_probe.py):
//!   CS_WORD_CERT=cert.pem CS_WORD_KEY=key.pem cargo run --example wordrelay_probe -- 3456
//! Prints every panel event as a line ("OPEN id origin", "TEXT id json", "CLOSE id") and sends each line typed on
//! stdin ("SEND id json") to that panel.
use std::{io::BufRead, sync::Arc};

fn main() {
    let port: u16 = std::env::args().nth(1).and_then(|p| p.parse().ok()).unwrap_or(3456);
    let home = std::env::var("HOME").map(std::path::PathBuf::from).unwrap_or_default();
    let (identity, from) = inkling_lib::wordrelay::identity(&home).expect("a certificate (CS_WORD_CERT / CS_WORD_KEY)");
    let relay = inkling_lib::wordrelay::start(port, identity, from, Arc::new(|e| match e {
        inkling_lib::wordrelay::Event::Open { id, origin } => println!("OPEN {id} {origin}"),
        inkling_lib::wordrelay::Event::Text { id, text } => println!("TEXT {id} {text}"),
        inkling_lib::wordrelay::Event::Close { id } => println!("CLOSE {id}"),
    }))
    .expect("the relay starts");
    println!("READY {port}");
    for line in std::io::stdin().lock().lines().map_while(Result::ok) {
        if let Some(rest) = line.strip_prefix("SEND ") {
            if let Some((id, json)) = rest.split_once(' ') {
                relay.send(id.parse().unwrap_or(0), json.to_string());
            }
        }
    }
}
