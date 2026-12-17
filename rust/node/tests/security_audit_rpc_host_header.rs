//! Security audit finding #14 (2026-12-17, fixed): the RPC server's only
//! CSRF defense was rejecting any POST that carries an Origin header,
//! which a browser attaches to every genuinely cross-origin request -- but
//! a browser sends no Origin header at all for a request it believes is
//! same-origin, and DNS rebinding (repointing an attacker-controlled
//! domain's DNS at 127.0.0.1 mid-session) is exactly a technique for
//! making it believe that. The literal `Host` header, which still
//! reflects the URL the page's script targeted rather than wherever that
//! domain's DNS currently resolves, was never checked at all -- and the
//! GET endpoints had no CSRF defense whatsoever, Origin-based or
//! otherwise. See `sixcoin/rpc.py`'s identical fix and
//! `tests/test_security_audit.py::test_finding14_...`.

use std::io::{BufRead, BufReader, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::Arc;
use std::time::Duration;

use sixcoin_core::block::genesis_block;
use sixcoin_core::params::Params;
use sixcoin_crypto::KeyPair;
use sixcoin_node::node::Node;
use sixcoin_node::rpc::run_rpc_server;

fn free_port() -> u16 {
    let probe = TcpListener::bind("127.0.0.1:0").unwrap();
    probe.local_addr().unwrap().port()
}

fn request(port: u16, method: &str, path: &str, host_header: &str, body: Option<&str>) -> u16 {
    let mut stream = TcpStream::connect(("127.0.0.1", port)).unwrap();
    stream.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
    let body = body.unwrap_or("");
    let req = format!(
        "{method} {path} HTTP/1.1\r\nHost: {host_header}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    stream.write_all(req.as_bytes()).unwrap();
    let mut reader = BufReader::new(stream);
    let mut status_line = String::new();
    reader.read_line(&mut status_line).unwrap();
    // "HTTP/1.1 200 OK\r\n" -> 200
    status_line.split_whitespace().nth(1).unwrap().parse().unwrap()
}

#[test]
fn rpc_rejects_requests_with_an_unexpected_host_header() {
    let params = Params::local_dev();
    let miner_kp = KeyPair::generate();
    let miner_address = miner_kp.address(params.address_version_byte);
    let genesis = genesis_block(
        &miner_address,
        params.target_from_bits(params.initial_difficulty_bits),
        params.genesis_timestamp,
        params.address_version_byte,
        params.subsidy_at_height(0),
    )
    .unwrap();

    let node = Node::new("127.0.0.1", free_port(), genesis, params, Some("n".to_string()), None).unwrap();
    let rpc_port = free_port();
    run_rpc_server(Arc::clone(&node), "127.0.0.1", rpc_port).unwrap();
    std::thread::sleep(Duration::from_millis(100));

    // A real client's Host header always matches what it actually
    // connected to -- this must keep working.
    let status = request(rpc_port, "GET", "/info", &format!("127.0.0.1:{rpc_port}"), None);
    assert_eq!(status, 200, "a request with the real Host header must still be served");

    // DNS rebinding: the TCP connection still physically reaches
    // 127.0.0.1, but the Host header reflects the attacker's own domain.
    let status = request(rpc_port, "GET", "/info", "attacker-controlled-domain.example:1337", None);
    assert_eq!(status, 403, "GET /info with a spoofed Host header must be rejected, got {status}");

    let status = request(
        rpc_port,
        "POST",
        "/mine",
        "attacker-controlled-domain.example:1337",
        Some(r#"{"blocks":1,"address":"x"}"#),
    );
    assert_eq!(status, 403, "POST /mine with a spoofed Host header must be rejected, got {status}");
}
