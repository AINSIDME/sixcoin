//! The exact byte encoding every hash and signature in SixCoin covers.
//!
//! Ported from `sixcoin/serialize.py`'s `canonical_bytes`, which is just
//! `json.dumps(obj, sort_keys=True, separators=(",", ":"))` encoded as UTF-8.
//! This must match that output byte-for-byte for every value the Python
//! node can produce, including Python's `ensure_ascii=True` default string
//! escaping and arbitrary-precision integers (a PoW `target` can be up to
//! 256 bits, far past `i128`) -- a single differing byte here computes a
//! different hash than the live chain, which is a fork, not a bug report.

use num_bigint::BigUint;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Canonical {
    Int(i128),
    Big(BigUint),
    Str(String),
    Arr(Vec<Canonical>),
    /// Order doesn't matter: `to_bytes` sorts entries by key, exactly as
    /// Python's `sort_keys=True` does, regardless of insertion order here.
    Obj(Vec<(String, Canonical)>),
}

impl Canonical {
    pub fn str(s: impl Into<String>) -> Self {
        Canonical::Str(s.into())
    }

    /// Looks up a key if this is an `Obj`; `None` for every other variant
    /// or a missing key.
    pub fn get(&self, key: &str) -> Option<&Canonical> {
        match self {
            Canonical::Obj(entries) => entries.iter().find(|(k, _)| k == key).map(|(_, v)| v),
            _ => None,
        }
    }

    pub fn as_str(&self) -> Option<&str> {
        match self {
            Canonical::Str(s) => Some(s.as_str()),
            _ => None,
        }
    }

    pub fn obj(entries: Vec<(&str, Canonical)>) -> Self {
        Canonical::Obj(entries.into_iter().map(|(k, v)| (k.to_string(), v)).collect())
    }

    pub fn to_bytes(&self) -> Vec<u8> {
        let mut out = String::new();
        self.write(&mut out);
        out.into_bytes()
    }

    fn write(&self, out: &mut String) {
        match self {
            Canonical::Int(n) => out.push_str(&n.to_string()),
            Canonical::Big(n) => out.push_str(&n.to_string()),
            Canonical::Str(s) => write_json_string(s, out),
            Canonical::Arr(items) => {
                out.push('[');
                for (i, item) in items.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    item.write(out);
                }
                out.push(']');
            }
            Canonical::Obj(entries) => {
                let mut sorted: Vec<&(String, Canonical)> = entries.iter().collect();
                sorted.sort_by(|a, b| a.0.cmp(&b.0));
                out.push('{');
                for (i, (k, v)) in sorted.iter().enumerate() {
                    if i > 0 {
                        out.push(',');
                    }
                    write_json_string(k, out);
                    out.push(':');
                    v.write(out);
                }
                out.push('}');
            }
        }
    }
}

/// Matches CPython json's `ensure_ascii=True` (the default, and what
/// `sixcoin/serialize.py` uses): escape `"` and `\`, the standard short
/// escapes, every other control character, and anything outside printable
/// ASCII (0x20..=0x7E) as `\uXXXX` (with a surrogate pair above the BMP).
fn write_json_string(s: &str, out: &mut String) {
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0C}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 || (c as u32) > 0x7E => {
                let cp = c as u32;
                if cp > 0xFFFF {
                    let cp2 = cp - 0x10000;
                    let hi = 0xD800 + (cp2 >> 10);
                    let lo = 0xDC00 + (cp2 & 0x3FF);
                    out.push_str(&format!("\\u{:04x}\\u{:04x}", hi, lo));
                } else {
                    out.push_str(&format!("\\u{:04x}", cp));
                }
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_python_sort_keys_and_separators() {
        // Equivalent to Python: json.dumps({"b": 1, "a": [1, "x"]}, sort_keys=True, separators=(",", ":"))
        // -> '{"a":[1,"x"],"b":1}'
        let value = Canonical::obj(vec![
            ("b", Canonical::Int(1)),
            ("a", Canonical::Arr(vec![Canonical::Int(1), Canonical::str("x")])),
        ]);
        assert_eq!(
            String::from_utf8(value.to_bytes()).unwrap(),
            r#"{"a":[1,"x"],"b":1}"#
        );
    }

    #[test]
    fn escapes_non_ascii_like_python_ensure_ascii() {
        // Python: json.dumps("\u00f1") == '"\\u00f1"'. Built with `format!`
        // rather than a literal escape sequence in source, since a raw
        // string here is not reliably kept as literal backslash-u text
        // through every text pipeline this file may pass through.
        let ch = char::from_u32(0x00f1).unwrap();
        let value = Canonical::str(ch.to_string());
        let expected = format!("\"\\u{:04x}\"", ch as u32);
        assert_eq!(String::from_utf8(value.to_bytes()).unwrap(), expected);
    }

    #[test]
    fn big_integer_renders_as_bare_digits() {
        let target: BigUint = "55213970774324510299478046898216203619608871777363092441300193790394367"
            .parse()
            .unwrap();
        let value = Canonical::Big(target.clone());
        assert_eq!(String::from_utf8(value.to_bytes()).unwrap(), target.to_string());
    }
}
