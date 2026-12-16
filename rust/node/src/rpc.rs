//! Local-only HTTP control-plane API for a running node, ported from
//! `sixcoin/rpc.py`. Bound to `127.0.0.1` only by whoever calls
//! `run_rpc_server` -- never exposed to the P2P network or other
//! machines, and a separate port/protocol from P2P gossip entirely.

use std::collections::HashMap;
use std::sync::Arc;
use std::thread;

use tiny_http::{Method, Response, Server};

use sixcoin_core::block::Block;
use sixcoin_core::tx::Transaction;

use crate::node::Node;

const MAX_BODY_BYTES: u64 = 1_000_000;

pub fn run_rpc_server(node: Arc<Node>, host: &str, port: u16) -> std::io::Result<()> {
    let server = Server::http((host, port)).map_err(|e| std::io::Error::other(e.to_string()))?;
    thread::spawn(move || {
        for request in server.incoming_requests() {
            let node = Arc::clone(&node);
            thread::spawn(move || handle(node, request));
        }
    });
    Ok(())
}

fn respond_json(request: tiny_http::Request, status: u16, body: serde_json::Value) {
    let data = serde_json::to_vec(&body).unwrap_or_default();
    let header = tiny_http::Header::from_bytes(&b"Content-Type"[..], &b"application/json"[..]).expect("static header");
    let response = Response::from_data(data).with_status_code(status).with_header(header);
    let _ = request.respond(response);
}

fn handle(node: Arc<Node>, mut request: tiny_http::Request) {
    let method = request.method().clone();
    let url = request.url().to_string();
    let (path, query) = url.split_once('?').unwrap_or((url.as_str(), ""));
    let path = path.to_string();
    let qs = parse_qs(query);

    match method {
        Method::Get => handle_get(&node, request, &path, &qs),
        Method::Post => {
            // Security audit finding (2026-12-16): binding to 127.0.0.1 stops
            // other machines, not a malicious *webpage* open in the same
            // browser on this machine -- see sixcoin/rpc.py's matching fix
            // for the full reasoning. Every legitimate caller of this raw
            // node RPC is a non-browser HTTP client (the wallet CLI,
            // docs/sixcoin-web.py's server-side proxy, curl) that never
            // sends an `Origin` header; rejecting any request that does
            // blocks browser-based CSRF without affecting any real caller.
            if request.headers().iter().any(|h| h.field.equiv("Origin")) {
                respond_json(request, 403, serde_json::json!({"error": "cross-origin requests are not allowed"}));
                return;
            }
            if request.body_length().is_some_and(|len| len as u64 > MAX_BODY_BYTES) {
                respond_json(request, 413, serde_json::json!({"error": "payload too large"}));
                return;
            }
            let mut body = String::new();
            if request.as_reader().read_to_string(&mut body).is_err() {
                respond_json(request, 400, serde_json::json!({"error": "invalid body"}));
                return;
            }
            handle_post(&node, request, &path, &body);
        }
        _ => respond_json(request, 404, serde_json::json!({"error": "unknown endpoint"})),
    }
}

fn handle_get(node: &Arc<Node>, request: tiny_http::Request, path: &str, qs: &HashMap<String, String>) {
    match path {
        "/info" => respond_json(request, 200, node.info()),
        "/utxos" => {
            let hash160 = qs.get("hash160").cloned().unwrap_or_default();
            let utxos = node.spendable_utxos_for(&hash160);
            respond_json(request, 200, serde_json::json!({"utxos": utxos}));
        }
        "/balance" => {
            let hash160 = qs.get("hash160").cloned().unwrap_or_default();
            let bal = node.balance_of_hash160(&hash160);
            respond_json(request, 200, serde_json::json!({"balance": bal}));
        }
        "/block" => {
            let (hash_opt, block_json) = if let Some(height) = qs.get("height").and_then(|h| h.parse::<u64>().ok()) {
                match node.block_json_by_height(height) {
                    Some((h, j)) => (Some(h), Some(j)),
                    None => (None, None),
                }
            } else if let Some(hash) = qs.get("hash") {
                (Some(hash.clone()), node.block_json_by_hash(hash))
            } else {
                (None, None)
            };
            match block_json {
                Some(bj) => respond_json(request, 200, serde_json::json!({"block": bj, "hash": hash_opt})),
                None => respond_json(request, 404, serde_json::json!({"error": "not found"})),
            }
        }
        "/log" => {
            let n = qs.get("n").and_then(|v| v.parse::<usize>().ok()).unwrap_or(50);
            respond_json(request, 200, serde_json::json!({"log": node.log_tail(n)}));
        }
        _ => respond_json(request, 404, serde_json::json!({"error": "unknown endpoint"})),
    }
}

fn handle_post(node: &Arc<Node>, request: tiny_http::Request, path: &str, body: &str) {
    let raw = if body.is_empty() { "{}" } else { body };
    let payload: serde_json::Value = match serde_json::from_str(raw) {
        Ok(v) => v,
        Err(_) => {
            respond_json(request, 400, serde_json::json!({"error": "invalid JSON"}));
            return;
        }
    };
    match path {
        "/mine" => {
            let count = payload.get("blocks").and_then(|v| v.as_u64()).unwrap_or(1);
            let Some(address) = payload.get("address").and_then(|v| v.as_str()) else {
                respond_json(request, 400, serde_json::json!({"error": "missing address"}));
                return;
            };
            match node.try_mine_blocks(count, address, 50_000_000) {
                Some(mined) => respond_json(
                    request, 200,
                    serde_json::json!({"mined": mined, "tip_height": node.tip_height()}),
                ),
                None => respond_json(
                    request, 409,
                    serde_json::json!({"error": "Ya hay un intento de minería en curso."}),
                ),
            }
        }
        "/submit_tx" => {
            let Some(td) = payload.get("tx") else {
                respond_json(request, 400, serde_json::json!({"error": "missing tx"}));
                return;
            };
            let tx = match Transaction::from_json(td) {
                Ok(tx) => tx,
                Err(e) => {
                    respond_json(request, 400, serde_json::json!({"error": e.to_string()}));
                    return;
                }
            };
            let txid = tx.txid();
            match node.accept_transaction(tx, None) {
                Ok(fee) => respond_json(request, 200, serde_json::json!({"txid": txid, "fee": fee})),
                Err(e) => respond_json(request, 400, serde_json::json!({"error": e.to_string()})),
            }
        }
        "/submit_block" => {
            let Some(bd) = payload.get("block") else {
                respond_json(request, 400, serde_json::json!({"error": "missing block"}));
                return;
            };
            match Block::from_json(bd) {
                Ok(block) => {
                    node.try_accept_block(block, None);
                    respond_json(request, 200, serde_json::json!({"ok": true}));
                }
                Err(e) => respond_json(request, 400, serde_json::json!({"error": e.to_string()})),
            }
        }
        _ => respond_json(request, 404, serde_json::json!({"error": "unknown endpoint"})),
    }
}

fn parse_qs(query: &str) -> HashMap<String, String> {
    let mut map = HashMap::new();
    for pair in query.split('&') {
        if pair.is_empty() {
            continue;
        }
        let mut it = pair.splitn(2, '=');
        let k = it.next().unwrap_or("");
        let v = it.next().unwrap_or("");
        map.insert(percent_decode(k), percent_decode(v));
    }
    map
}

fn percent_decode(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'%' if i + 2 < bytes.len() => {
                let hex = std::str::from_utf8(&bytes[i + 1..i + 3]).ok();
                match hex.and_then(|h| u8::from_str_radix(h, 16).ok()) {
                    Some(byte) => {
                        out.push(byte);
                        i += 3;
                    }
                    None => {
                        out.push(bytes[i]);
                        i += 1;
                    }
                }
            }
            b'+' => {
                out.push(b' ');
                i += 1;
            }
            b => {
                out.push(b);
                i += 1;
            }
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}
