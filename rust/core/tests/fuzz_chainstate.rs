//! Property-based fuzzing of `Blockchain::accept_block`'s reorg/side-branch
//! logic, generalizing the real bug found and fixed in this same change: a
//! losing side-branch probe permanently deleted undo data for blocks that
//! get put right back onto the active chain a few lines later, so a later
//! block forking at or before that same point panicked ("every active
//! block has undo data") instead of being rejected or accepted cleanly.
//! That was found by hand, from one specific sequence (mining continuously
//! against a real competing miner on the live mainnet). This throws many
//! random fork shapes at the same code path -- a random number of losing
//! probes of random length, all forking at the same point, followed by a
//! real winning reorg through that point -- and requires only that nothing
//! ever panics and the chain ends up on the winning branch.

use num_bigint::BigUint;
use proptest::prelude::*;
use proptest::test_runner::Config;

use sixcoin_core::block::{genesis_block, Block};
use sixcoin_core::chainstate::{AcceptResult, Blockchain};
use sixcoin_core::params::Params;
use sixcoin_crypto::KeyPair;

/// One block honestly mined on top of `parent` at local-dev's low initial
/// difficulty. `*counter` is a single counter shared by every block mined
/// anywhere in a test run, incremented on every call: using it as the
/// block's timestamp keeps every header unique (so sibling branches at the
/// same height never collide on an identical hash) while staying tiny
/// compared to the +7200s future-drift tolerance and always non-decreasing
/// along any one lineage (each call's value is strictly greater than the
/// last), satisfying both of `validate_block_structure`'s timestamp checks.
fn mine_child(chain: &Blockchain, parent: &Block, height: u64, miner_address: &str, counter: &mut u64) -> Block {
    let mut t = chain.build_block_template(height, vec![], miner_address).unwrap();
    t.prev_hash = parent.block_hash().unwrap();
    *counter += 1;
    t.timestamp = chain.params.genesis_timestamp + *counter;
    assert!(sixcoin_core::miner::mine(&mut t, 10_000_000).unwrap(), "mining must succeed quickly at local-dev difficulty");
    t
}

/// Mines a full branch of `len` blocks forking directly off `fork_parent`,
/// submitting each one to `chain` in order (so none of them is ever an
/// orphan) and returns the branch's own total chainwork plus its last
/// block.
fn mine_and_submit_branch(
    chain: &mut Blockchain,
    fork_parent: &Block,
    fork_height: u64,
    len: usize,
    miner_address: &str,
    counter: &mut u64,
) -> (BigUint, Block, Vec<AcceptResult>) {
    let mut parent = fork_parent.clone();
    let mut total_work = BigUint::from(0u32);
    let mut results = Vec::with_capacity(len);
    for i in 0..len {
        let child = mine_child(chain, &parent, fork_height + 1 + i as u64, miner_address, counter);
        total_work += child.chainwork();
        let result = chain.accept_block(child.clone()).expect("every block here is individually valid");
        results.push(result);
        parent = child;
    }
    (total_work, parent, results)
}

proptest! {
    // `timeout` bounds each individual case's wall-clock time (ms): if one
    // ever genuinely hangs (e.g. a real deadlock introduced by a future
    // change), the case fails with a clear "timed out" diagnostic instead
    // of the whole run blocking indefinitely with no indication of why.
    // Investigated 2026-12-19: a run that looked hung turned out to be real
    // PoW work (local_dev's initial_difficulty_bits=16 is not literally
    // trivial) plus heavy CPU contention from an unrelated, legitimate
    // long-running local miner/node process on the same machine -- a single
    // case was measured taking up to ~55s under that contention, with
    // build_block_template/accept_block themselves both sub-millisecond
    // (confirmed by temporary timing instrumentation, since reverted).
    // 180s per case leaves ample headroom above that measurement so normal
    // contention never trips this, while an actual future deadlock (which
    // would never complete, however long given) still fails eventually
    // instead of hanging forever. This does not reduce the case count or
    // weaken any assertion.
    #![proptest_config(Config { cases: 24, timeout: 180_000, ..Config::default() })]

    #[test]
    fn random_losing_probes_then_a_real_reorg_never_panic_and_the_winner_takes_the_tip(
        probe_lengths in proptest::collection::vec(1usize..4, 0..6),
        winner_extra in 1usize..4,
    ) {
        let params = Params::local_dev();
        let miner_kp = KeyPair::generate();
        let miner_address = miner_kp.address(params.address_version_byte);
        let genesis = genesis_block(
            &miner_address,
            params.target_from_bits(params.initial_difficulty_bits),
            params.genesis_timestamp,
            params.address_version_byte,
            params.subsidy_at_height(0),
        ).unwrap();
        let mut chain = Blockchain::new(genesis.clone(), params.clone()).unwrap();
        let mut counter: u64 = 0;

        // The real main chain: 3 honestly-mined blocks forking at genesis.
        const MAIN_LEN: usize = 3;
        let (_main_work, main_tip, main_results) =
            mine_and_submit_branch(&mut chain, &genesis, 0, MAIN_LEN, &miner_address, &mut counter);
        for r in &main_results {
            prop_assert_eq!(*r, AcceptResult::Connected);
        }
        prop_assert_eq!(chain.tip_hash(), main_tip.block_hash().unwrap());

        // A random number of losing probes, each forking at genesis again
        // (the same fork point every time), each of random length 1..=3 --
        // never strictly more chainwork than the 3-block main chain, so
        // every single one must be rejected back to a side branch, exactly
        // the kind of repeated pop-then-restore that corrupted undo data
        // before the fix.
        for &len in probe_lengths.iter() {
            let (_work, probe_tip, results) =
                mine_and_submit_branch(&mut chain, &genesis, 0, len, &miner_address, &mut counter);
            prop_assert_eq!(*results.last().unwrap(), AcceptResult::AcceptedSideBranch);
            let _ = probe_tip;
            prop_assert_eq!(chain.tip_hash(), main_tip.block_hash().unwrap(), "a losing probe must never move the tip");
        }

        // Now a real winning branch, forking at that exact same point, with
        // enough extra length to strictly beat the main chain's chainwork.
        let winner_len = MAIN_LEN + winner_extra;
        let (_work, winner_tip, winner_results) =
            mine_and_submit_branch(&mut chain, &genesis, 0, winner_len, &miner_address, &mut counter);
        // Somewhere in this branch, chainwork must have tipped over and
        // triggered a real reorg -- but *which* individual block reports
        // "Reorged" depends on how much longer than strictly necessary the
        // branch is: once it has taken over the active chain, every further
        // block in the same branch is just a plain extension of what is now
        // the live tip, and reports "Connected", not "Reorged" again.
        prop_assert!(
            winner_results.iter().any(|r| *r == AcceptResult::Reorged),
            "at least one block in the winning branch must trigger a real reorg: {winner_results:?}"
        );
        prop_assert!(
            matches!(*winner_results.last().unwrap(), AcceptResult::Connected | AcceptResult::Reorged),
            "the winning branch's last block must end up on the active chain, got {:?}",
            winner_results.last().unwrap()
        );
        prop_assert_eq!(chain.tip_hash(), winner_tip.block_hash().unwrap(), "the winning branch must take over the tip");
        prop_assert_eq!(chain.tip_height(), winner_len as u64);
    }
}
