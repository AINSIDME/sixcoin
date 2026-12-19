//! `sixcoin-node <command> ...` -- CLI entrypoint, ported from
//! `sixcoin/cli.py`. Subcommands: genesis-init, node, node-info,
//! wallet-newaddress, wallet-balance, wallet-encrypt, wallet-send,
//! wallet-mine.

use std::io::Write;
use std::path::PathBuf;
use std::sync::Arc;

use clap::{Parser, Subcommand};

use sixcoin_core::block::{genesis_block, Block};
use sixcoin_core::params::Params;
use sixcoin_wallet::{approve_and_sign, migrate_to_encrypted, prepare_send, SpendableUtxo, Wallet};

use sixcoin_node::node::Node;
use sixcoin_node::rpc::run_rpc_server;

#[derive(Parser)]
#[command(name = "sixcoin-node")]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Create a shared genesis.json for a network profile.
    GenesisInit {
        #[arg(long)]
        address: String,
        #[arg(long, default_value = "genesis.json")]
        out: String,
        #[arg(long = "network-profile", default_value = "local-dev")]
        network_profile: String,
    },
    /// Run a node (P2P + RPC) using a genesis.json.
    Node {
        #[arg(long, default_value = "127.0.0.1")]
        host: String,
        #[arg(long)]
        port: u16,
        #[arg(long = "rpc-host", default_value = "127.0.0.1")]
        rpc_host: String,
        #[arg(long = "rpc-port")]
        rpc_port: u16,
        #[arg(long, default_value = "genesis.json")]
        genesis: String,
        /// Comma-separated host:port list.
        #[arg(long, default_value = "")]
        peers: String,
        #[arg(long = "hybrid-pq")]
        hybrid_pq: bool,
        #[arg(long, default_value = "")]
        name: String,
        /// Path to persist the chain to disk; loaded (and re-validated) on startup if present.
        #[arg(long = "chain-store")]
        chain_store: Option<String>,
        /// Used only if --genesis's file predates network_profile tagging.
        #[arg(long = "network-profile", default_value = "local-dev")]
        network_profile: String,
    },
    NodeInfo {
        #[arg(long)]
        rpc: String,
    },
    WalletNewaddress {
        #[arg(long)]
        wallet: String,
        #[arg(long, default_value = "")]
        label: String,
        /// Skip attaching a post-quantum (ML-DSA) key. By default every new address gets
        /// one, so it can always send on a network that requires hybrid signatures
        /// (mainnet does) without a separate 'wallet-addpq' step later.
        #[arg(long = "no-pq")]
        no_pq: bool,
        #[arg(long = "network-profile", default_value = "local-dev")]
        network_profile: String,
        /// Name of an env var holding the wallet passphrase -- never pass a passphrase as a bare argument.
        #[arg(long = "passphrase-env")]
        passphrase_env: Option<String>,
    },
    WalletAddpq {
        #[arg(long)]
        wallet: String,
        #[arg(long)]
        address: String,
        #[arg(long, default_value = "")]
        label: String,
        /// Overwrite an existing PQ key for this address. Refused by default: this would
        /// permanently break spending any 'p2pkh_hybrid' funds already received under the
        /// old key, which this wallet has no way to check for on its own.
        #[arg(long)]
        force: bool,
        #[arg(long = "network-profile", default_value = "local-dev")]
        network_profile: String,
        #[arg(long = "passphrase-env")]
        passphrase_env: Option<String>,
    },
    /// Print the 'sixc-hybrid:1:...' receive descriptor for an address that already has a
    /// PQ key -- share this (not the bare address) to receive genuinely post-quantum-bound
    /// ('p2pkh_hybrid') funds.
    WalletHybridAddress {
        #[arg(long)]
        wallet: String,
        #[arg(long)]
        address: String,
        #[arg(long = "network-profile", default_value = "local-dev")]
        network_profile: String,
        #[arg(long = "passphrase-env")]
        passphrase_env: Option<String>,
    },
    WalletBalance {
        #[arg(long)]
        rpc: String,
        #[arg(long)]
        address: String,
        #[arg(long = "network-profile", default_value = "local-dev")]
        network_profile: String,
    },
    WalletEncrypt {
        #[arg(long)]
        wallet: String,
        /// Name of an env var holding the new passphrase -- never pass a passphrase as a bare argument.
        #[arg(long = "passphrase-env")]
        passphrase_env: String,
        /// Skip writing a cleartext .bak copy first (not recommended).
        #[arg(long = "no-backup")]
        no_backup: bool,
    },
    WalletSend {
        #[arg(long)]
        wallet: String,
        #[arg(long)]
        rpc: String,
        #[arg(long)]
        frm: String,
        #[arg(long)]
        to: String,
        #[arg(long)]
        amount: u64,
        #[arg(long, default_value_t = 0)]
        fee: u64,
        #[arg(long)]
        yes: bool,
        /// Sign with each input address's paired ML-DSA-44 key too, if it has one.
        #[arg(long = "hybrid-pq")]
        hybrid_pq: bool,
        #[arg(long = "network-profile", default_value = "local-dev")]
        network_profile: String,
        #[arg(long = "passphrase-env")]
        passphrase_env: Option<String>,
    },
    WalletMine {
        #[arg(long)]
        rpc: String,
        #[arg(long)]
        address: String,
        #[arg(long, default_value_t = 1)]
        blocks: u64,
    },
}

fn main() {
    let cli = Cli::parse();
    if let Err(e) = run(cli.command) {
        eprintln!("error: {e}");
        std::process::exit(1);
    }
}

fn block_to_json(block: &Block) -> serde_json::Value {
    serde_json::from_slice(&block.to_canonical().to_bytes()).expect("canonical bytes are always valid JSON")
}

fn run(command: Command) -> Result<(), String> {
    match command {
        Command::GenesisInit { address, out, network_profile } => cmd_genesis_init(&address, &out, &network_profile),
        Command::Node { host, port, rpc_host, rpc_port, genesis, peers, hybrid_pq, name, chain_store, network_profile } => {
            cmd_node(&host, port, &rpc_host, rpc_port, &genesis, &peers, hybrid_pq, &name, chain_store, &network_profile)
        }
        Command::NodeInfo { rpc } => cmd_node_info(&rpc),
        Command::WalletNewaddress { wallet, label, no_pq, network_profile, passphrase_env } => {
            cmd_wallet_newaddress(&wallet, &label, no_pq, &network_profile, passphrase_env.as_deref())
        }
        Command::WalletAddpq { wallet, address, label, force, network_profile, passphrase_env } => {
            cmd_wallet_addpq(&wallet, &address, &label, force, &network_profile, passphrase_env.as_deref())
        }
        Command::WalletHybridAddress { wallet, address, network_profile, passphrase_env } => {
            cmd_wallet_hybrid_address(&wallet, &address, &network_profile, passphrase_env.as_deref())
        }
        Command::WalletBalance { rpc, address, network_profile } => cmd_wallet_balance(&rpc, &address, &network_profile),
        Command::WalletEncrypt { wallet, passphrase_env, no_backup } => cmd_wallet_encrypt(&wallet, &passphrase_env, no_backup),
        Command::WalletSend { wallet, rpc, frm, to, amount, fee, yes, hybrid_pq, network_profile, passphrase_env } => {
            cmd_wallet_send(&wallet, &rpc, &frm, &to, amount, fee, yes, hybrid_pq, &network_profile, passphrase_env.as_deref())
        }
        Command::WalletMine { rpc, address, blocks } => cmd_wallet_mine(&rpc, &address, blocks),
    }
}

fn cmd_genesis_init(address: &str, out: &str, network_profile: &str) -> Result<(), String> {
    let params = Params::by_name(network_profile).ok_or_else(|| format!("unknown network profile {network_profile:?}"))?;
    let target = params.target_from_bits(params.initial_difficulty_bits);
    let genesis = genesis_block(address, target, params.genesis_timestamp, params.address_version_byte, params.subsidy_at_height(0))
        .map_err(|e| e.to_string())?;
    let doc = serde_json::json!({
        "genesis": block_to_json(&genesis),
        "network_profile": network_profile,
    });
    std::fs::write(out, serde_json::to_string_pretty(&doc).unwrap()).map_err(|e| e.to_string())?;
    println!("network profile: {network_profile} (magic={:?})", params.network_magic);
    println!("genesis hash: {}", genesis.block_hash().map_err(|e| e.to_string())?);
    println!("wrote {out}");
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn cmd_node(
    host: &str,
    port: u16,
    rpc_host: &str,
    rpc_port: u16,
    genesis_path: &str,
    peers: &str,
    hybrid_pq: bool,
    name: &str,
    chain_store: Option<String>,
    network_profile: &str,
) -> Result<(), String> {
    let gdata: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(genesis_path).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
    let profile = gdata.get("network_profile").and_then(|v| v.as_str()).unwrap_or(network_profile).to_string();
    let mut params = Params::by_name(&profile).ok_or_else(|| format!("unknown network profile {profile:?}"))?;
    params.require_hybrid_pq = hybrid_pq;
    let genesis = Block::from_json(gdata.get("genesis").ok_or("genesis.json missing 'genesis' field")?).map_err(|e| e.to_string())?;
    let genesis_hash = genesis.block_hash().map_err(|e| e.to_string())?;

    let chain_store_path = chain_store.clone().map(PathBuf::from);
    let node = Node::new(host, port, genesis, params.clone(), if name.is_empty() { None } else { Some(name.to_string()) }, chain_store_path)
        .map_err(|e| e.to_string())?;

    if let Some(store) = &chain_store {
        let loaded = node.load_chain_store().map_err(|e| e.to_string())?;
        println!("[{}] loaded {loaded} block(s) from {store}, tip height {}", node.name, node.tip_height());
    }
    node.start().map_err(|e| e.to_string())?;
    run_rpc_server(Arc::clone(&node), rpc_host, rpc_port).map_err(|e| e.to_string())?;
    println!("[{}] network profile: {profile} (magic={:?})", node.name, params.network_magic);
    println!("[{}] p2p listening on {host}:{port}, rpc on {rpc_host}:{rpc_port}", node.name);
    println!("[{}] genesis {}  tip height {}", node.name, &genesis_hash[..16.min(genesis_hash.len())], node.tip_height());

    if !peers.is_empty() {
        for p in peers.split(',') {
            let Some((h, pt)) = p.split_once(':') else { continue };
            let Ok(pt) = pt.parse::<u16>() else { continue };
            node.connect_peer_with_retry(h, pt);
            println!("[{}] connecting to {p} (retrying with backoff until it succeeds or the node stops)", node.name);
        }
    }

    // Runs until the process is killed. Chain-store persistence happens
    // after every accepted block (see node::Node::try_accept_block /
    // mine_blocks), not only at shutdown, so skipping a graceful
    // SIGINT/Ctrl+C handler here costs no durability.
    loop {
        std::thread::sleep(std::time::Duration::from_secs(1));
    }
}

fn cmd_node_info(rpc: &str) -> Result<(), String> {
    let result: serde_json::Value = ureq::get(&format!("{rpc}/info")).call().map_err(|e| e.to_string())?.into_json().map_err(|e| e.to_string())?;
    println!("{}", serde_json::to_string_pretty(&result).unwrap());
    Ok(())
}

/// Passphrase to use for opening/creating `wallet_path`, or `None` for a
/// plain cleartext wallet. A named environment variable always wins (for
/// scripted/non-interactive use); otherwise, prompts interactively (no
/// echo) only if the file on disk is already encrypted, so creating a
/// brand-new cleartext wallet is never unexpectedly forced to be
/// interactive.
fn wallet_passphrase_for_open(passphrase_env: Option<&str>, wallet_path: &str) -> Result<Option<String>, String> {
    if let Some(env_name) = passphrase_env {
        return std::env::var(env_name).map(Some).map_err(|_| format!("environment variable {env_name:?} is not set"));
    }
    let path = std::path::Path::new(wallet_path);
    if path.exists() {
        if let Ok(raw) = std::fs::read_to_string(path) {
            if let Ok(parsed) = serde_json::from_str::<serde_json::Value>(&raw) {
                if parsed.get("encrypted").and_then(|v| v.as_bool()).unwrap_or(false) {
                    let p = rpassword::prompt_password(format!("Passphrase for {wallet_path}: ")).map_err(|e| e.to_string())?;
                    return Ok(Some(p));
                }
            }
        }
    }
    Ok(None)
}

fn cmd_wallet_newaddress(wallet: &str, label: &str, no_pq: bool, network_profile: &str, passphrase_env: Option<&str>) -> Result<(), String> {
    let params = Params::by_name(network_profile).ok_or_else(|| format!("unknown network profile {network_profile:?}"))?;
    let passphrase = wallet_passphrase_for_open(passphrase_env, wallet)?;
    let mut w = Wallet::open(wallet, passphrase).map_err(|e| e.to_string())?;
    let addr = w.new_address(label, params.address_version_byte, !no_pq).map_err(|e| e.to_string())?;
    // stdout carries exactly the address -- scripts rely on that; everything else goes to stderr
    println!("{addr}");
    if !w.is_encrypted {
        eprintln!(
            "note: this wallet file is NOT encrypted (cleartext private keys). See 'wallet-encrypt' to protect it with a passphrase."
        );
    }
    if no_pq {
        eprintln!(
            "note: created with --no-pq -- this address cannot send anything on a network that requires \
             hybrid signatures (mainnet does) until you run 'wallet-addpq' for it first."
        );
    } else {
        eprintln!(
            "hybrid receive descriptor (share this to receive genuinely PQ-bound funds): {}",
            w.hybrid_receive_descriptor(&addr).map_err(|e| e.to_string())?
        );
    }
    Ok(())
}

fn cmd_wallet_addpq(wallet: &str, address: &str, label: &str, force: bool, network_profile: &str, passphrase_env: Option<&str>) -> Result<(), String> {
    let params = Params::by_name(network_profile).ok_or_else(|| format!("unknown network profile {network_profile:?}"))?;
    let passphrase = wallet_passphrase_for_open(passphrase_env, wallet)?;
    let mut w = Wallet::open(wallet, passphrase).map_err(|e| e.to_string())?;
    w.add_pq_key(address, label, force, params.address_version_byte).map_err(|e| e.to_string())?;
    eprintln!("attached a new ML-DSA keypair to {address}");
    eprintln!(
        "note: this only lets the address sign hybrid transactions at all -- for genuine post-quantum \
         binding, share this address's hybrid receive descriptor with senders instead of the plain address:"
    );
    println!("{}", w.hybrid_receive_descriptor(address).map_err(|e| e.to_string())?);
    Ok(())
}

fn cmd_wallet_hybrid_address(wallet: &str, address: &str, network_profile: &str, passphrase_env: Option<&str>) -> Result<(), String> {
    let _params = Params::by_name(network_profile).ok_or_else(|| format!("unknown network profile {network_profile:?}"))?;
    let passphrase = wallet_passphrase_for_open(passphrase_env, wallet)?;
    let w = Wallet::open(wallet, passphrase).map_err(|e| e.to_string())?;
    println!("{}", w.hybrid_receive_descriptor(address).map_err(|e| e.to_string())?);
    Ok(())
}

fn cmd_wallet_balance(rpc: &str, address: &str, network_profile: &str) -> Result<(), String> {
    let params = Params::by_name(network_profile).ok_or_else(|| format!("unknown network profile {network_profile:?}"))?;
    let hash160 = hex::encode(
        sixcoin_crypto::address_to_hash160(address, params.address_version_byte).map_err(|_| "invalid address".to_string())?,
    );
    let result: serde_json::Value = ureq::get(&format!("{rpc}/balance"))
        .query("hash160", &hash160)
        .call()
        .map_err(|e| e.to_string())?
        .into_json()
        .map_err(|e| e.to_string())?;
    let balance = result.get("balance").and_then(|v| v.as_u64()).unwrap_or(0);
    println!("{balance} ({:.8} coins)", balance as f64 / sixcoin_core::params::COIN as f64);
    Ok(())
}

fn cmd_wallet_encrypt(wallet: &str, passphrase_env: &str, no_backup: bool) -> Result<(), String> {
    let passphrase = std::env::var(passphrase_env).map_err(|_| format!("environment variable {passphrase_env:?} is not set"))?;
    let backup = migrate_to_encrypted(wallet, &passphrase, !no_backup).map_err(|e| e.to_string())?;
    println!("{wallet} is now passphrase-encrypted");
    if let Some(b) = backup {
        println!(
            "cleartext backup kept at {} -- delete it securely once you have confirmed the new encrypted file opens with your passphrase",
            b.display()
        );
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn cmd_wallet_send(
    wallet: &str,
    rpc: &str,
    frm: &str,
    to: &str,
    amount: u64,
    fee: u64,
    yes: bool,
    hybrid_pq: bool,
    network_profile: &str,
    passphrase_env: Option<&str>,
) -> Result<(), String> {
    let params = Params::by_name(network_profile).ok_or_else(|| format!("unknown network profile {network_profile:?}"))?;
    let passphrase = wallet_passphrase_for_open(passphrase_env, wallet)?;
    let w = Wallet::open(wallet, passphrase).map_err(|e| e.to_string())?;
    let from_hash160 = hex::encode(
        sixcoin_crypto::address_to_hash160(frm, params.address_version_byte).map_err(|_| "invalid from-address".to_string())?,
    );
    let utxos_resp: serde_json::Value = ureq::get(&format!("{rpc}/utxos"))
        .query("hash160", &from_hash160)
        .call()
        .map_err(|e| e.to_string())?
        .into_json()
        .map_err(|e| e.to_string())?;
    let utxo_arr = utxos_resp.get("utxos").and_then(|v| v.as_array()).cloned().unwrap_or_default();
    let available: Vec<SpendableUtxo> = utxo_arr
        .iter()
        .filter_map(|u| {
            Some(SpendableUtxo {
                txid: u.get("txid")?.as_str()?.to_string(),
                index: u.get("index")?.as_i64()?,
                value: u.get("value")?.as_u64()?,
                address: frm.to_string(),
                script_type: u.get("type").and_then(|v| v.as_str()).unwrap_or("p2pkh").to_string(),
            })
        })
        .collect();

    // A destination may be a plain address or a "sixc-hybrid:1:..." receive
    // descriptor (see Wallet::hybrid_receive_descriptor) -- detect which and
    // build a genuinely PQ-bound "p2pkh_hybrid" output for the latter.
    let (to_address, to_pq_pubkey) = if to.starts_with(sixcoin_wallet::HYBRID_DESCRIPTOR_PREFIX) {
        let (addr, pk) = sixcoin_wallet::parse_hybrid_descriptor(to, params.address_version_byte).map_err(|e| e.to_string())?;
        (addr, Some(pk))
    } else {
        (to.to_string(), None)
    };

    let request = prepare_send(&available, &to_address, amount, fee, frm, params.network_magic, to_pq_pubkey)
        .map_err(|e| e.to_string())?;
    println!("--- Review before approving ---");
    println!("{}", request.human_summary());
    println!("--------------------------------");
    if !yes {
        print!("Sign and broadcast this exact transaction? [y/N] ");
        std::io::stdout().flush().ok();
        let mut answer = String::new();
        std::io::stdin().read_line(&mut answer).map_err(|e| e.to_string())?;
        if answer.trim().to_lowercase() != "y" {
            println!("aborted");
            return Ok(());
        }
    }

    let tx = approve_and_sign(&request, &w, params.address_version_byte, hybrid_pq).map_err(|e| e.to_string())?;
    let tx_json: serde_json::Value = serde_json::from_slice(&tx.to_canonical().to_bytes()).unwrap();
    let result: serde_json::Value = ureq::post(&format!("{rpc}/submit_tx"))
        .send_json(serde_json::json!({"tx": tx_json}))
        .map_err(|e| e.to_string())?
        .into_json()
        .map_err(|e| e.to_string())?;
    println!(
        "broadcast txid {} fee {}",
        result.get("txid").and_then(|v| v.as_str()).unwrap_or(""),
        result.get("fee").and_then(|v| v.as_u64()).unwrap_or(0)
    );
    Ok(())
}

fn cmd_wallet_mine(rpc: &str, address: &str, blocks: u64) -> Result<(), String> {
    let result: serde_json::Value = ureq::post(&format!("{rpc}/mine"))
        .send_json(serde_json::json!({"blocks": blocks, "address": address}))
        .map_err(|e| e.to_string())?
        .into_json()
        .map_err(|e| e.to_string())?;
    let mined = result.get("mined").and_then(|v| v.as_array()).map(|a| a.len()).unwrap_or(0);
    let tip = result.get("tip_height").and_then(|v| v.as_u64()).unwrap_or(0);
    println!("mined {mined} block(s), tip height now {tip}");
    Ok(())
}
