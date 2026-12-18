# Wallet test report

Status 2026-12-18. States exactly what was run and what was not — a gap
listed here is a real gap, not an oversight in writing this document.

## Automated: Python unit/integration tests

```
python -m pytest tests/ -q
→ 541 passed, 1 skipped (same pre-existing Windows-only skip as before this
  session's work -- test_finding16_...)
```

Of those 541, the ones added or changed by this session's wallet work:

- `tests/test_security_audit.py::test_finding20_mempool_and_block_validation_both_independently_reject_it`
  — drives the finding #20 attack through `Mempool.accept()` and a
  hand-built block fed to `Blockchain.accept_block()` (bypassing the
  mempool entirely), not just an isolated `verify_transaction()` call.
  Confirmed failing against pre-fix `sixcoin/transaction.py` (temporary
  revert via `git show 6732fb0~1:... > sixcoin/transaction.py`, restored
  afterward) before being trusted.
- `tests/test_wallet_encryption.py` — six new tests for the `sixc-wallet-web`
  CLI interop: round-trip (export then re-open), wrong password rejected,
  tampered ciphertext rejected, secret/passphrase never appear in the
  file's bytes, multi-key wallet requires an explicit `address=`, and
  `Wallet.save()` refuses on a web-format-loaded wallet rather than silently
  converting it.

**Not run this session:** the Rust test suite (`cargo test --workspace`).
Nothing in this session's work touched any `.rs` file — only
`sixcoin/wallet.py`, `docs/wallet.html`, and Python tests changed — so there
was no Rust-side change to verify. The last full Rust run referenced in this
repo's history is from the 2026-12-16/17 audit session
(`docs/SECURITY_AUDIT_2026-12-16.md` §4), not repeated here.

## Automated: scripted real-browser passes (not part of `pytest`, not in CI)

Run via the `browser-automation` skill driving an actual headless Chromium
against a local static file server for `docs/`. Each of the following was a
real browser executing the real `docs/wallet.html` JavaScript — not a
simulation or a unit test of extracted logic:

1. **Full create → verify → change-password → lock → unlock → wrong-password
   → legacy-import flow.** Create with a generated 32-character password;
   confirmed "Respaldo verificado" (self-check); downloaded the encrypted
   file and inspected it (`format: sixc-wallet-web v1`, expected fields);
   revealed the recovery key and confirmed it matched the in-page state;
   changed password with a custom passphrase, re-verified, re-downloaded;
   locked via "Limpiar esta pantalla"; unlocked from the second downloaded
   file with the new password, confirmed the same address came back; tried
   the wrong password against that same file, confirmed rejection with
   `wallet-output` staying hidden; imported the page's own known-answer-test
   raw key via the "avanzado" path, confirmed an address came back with no
   console errors anywhere in the whole run.
2. **Password UX.** A too-short/common custom password is flagged "Muy
   débil" and blocks "Continuar"; a mismatched confirm field is flagged and
   blocks "Continuar"; a long, varied custom password is accepted ("Fuerte");
   "Descargar" on a generated password produces a 32-character `.txt` file.
   Screenshots of the password-choice step and the post-creation/recovery-key
   view were visually inspected (see this session's transcript) — no
   overlapping or clipped text, no blank regions.
3. **Cross-implementation interop, bidirectional.**
   - CLI → browser: a wallet created with `sixcoin/wallet.py` (mainnet
     profile), exported with `export_web_wallet`, opened successfully in
     the real browser via "Recuperar una wallet," recovering the identical
     `secret_hex` and (once the mainnet profile was applied before export —
     see the caveat in `WALLET_FORMAT_SPEC.md`) the identical address.
   - Browser → CLI: the inverse direction (create in the simulated browser,
     decrypt the downloaded file with `sixcoin.wallet.Wallet` in Python) is
     exercised by test 1 above plus the Python-side round-trip tests in
     `tests/test_wallet_encryption.py` — not a second separate manual pass,
     since the same code path is what those automated tests already cover.

None of the above is wired into CI (`.github/workflows/ci.yml` runs
`pytest`/`cargo test`/dependency audits only) — a browser-automation pass
failing would not currently fail a GitHub Actions run. Adding it to CI is
listed as not yet done (see Known gaps below).

## What was explicitly NOT tested (do not assume these pass)

- **Real cross-device recovery.** Everything above ran on one machine, in
  one browser engine (Chromium via Playwright/patchright), sometimes across
  two local processes (Python CLI + a local static server) but never across
  two genuinely separate devices or operating systems. The mega-prompt that
  requested this work explicitly asked for a real cross-device test using
  only the backups a user would actually have; that has not happened.
- **Mobile browsers.** No testing on an actual phone/tablet, Android or iOS,
  touch input, or a mobile browser engine (Safari/WebKit, Chrome for
  Android). `docs/wallet.html`'s CSS already has some mobile breakpoints
  (inherited from before this session's changes, not newly added or
  verified here) — untested whether the new password-step/wallet-output UI
  added this session renders acceptably at small widths.
- **Fuzz/property-based/mutation testing of the new JavaScript.** The
  Python side benefits from this project's existing differential-fuzz
  corpus (`tests/test_differential_fuzz_corpus.py`) for consensus-level
  code, but that corpus does not exercise `docs/wallet.html`'s
  AES-GCM/PBKDF2 code at all. No fuzzer (JS or otherwise) has been pointed
  at the new browser encryption code.
- **Adversarial file inputs beyond "tampered ciphertext" and "wrong
  password."** Not tried: a `sixc-wallet-web` file with a missing field, an
  absurd `kdf.iterations` value (e.g. 0, or a number large enough to hang
  the page), a `ciphertext`/`salt`/`iv` of the wrong length, or a file many
  times larger than any real wallet file would be (a crude resource-limit
  probe). `decryptWalletPayload`'s `try`/`catch` around `crypto.subtle.decrypt`
  would catch most malformed-ciphertext cases generically, but this has not
  been verified case by case.
- **Independent/external review.** No one outside this session has reviewed
  this code. Per the standing instruction governing this work: do not treat
  any of the above as sufficient grounds to custody real funds without one.
- **Long-running auto-lock timing.** The 5-minute idle auto-lock
  (`WALLET_SECURITY.md`) was read in the source and reasoned about, not
  sat through in real time during this test pass (doing so would mean
  waiting 5 real minutes per run) — its `visibilitychange`-triggered path
  *was* exercised indirectly in that tests close/reopen pages, but the
  idle-timeout path specifically was not clocked.

## Known gaps in the testing process itself

- No CI job runs any of the browser-automation passes above; they are
  reproducible by a human following this document, not by `git push`.
- No regression test exists yet that would catch a future change
  accidentally breaking CLI↔browser interop (e.g. someone changing
  `_WEB_AAD` in Python without updating the matching constant in
  `docs/wallet.html`, or vice versa) other than this document's prose
  description of what to re-check by hand.
