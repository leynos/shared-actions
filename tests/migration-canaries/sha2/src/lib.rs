//! Check formatting and trait boundaries independently of package policy.

#[cfg(feature = "old-format")]
fn legacy_hex() -> String {
    use sha2::{Digest, Sha256};
    format!("{:x}", Sha256::digest(b""))
}

#[cfg(feature = "wrong-trait")]
fn mixed_traits() {
    fn accepts_old<T: old::Digest>() {}
    accepts_old::<sha2::Sha256>();
}

#[cfg(test)]
mod tests {
    use sha2::{Digest, Sha256};
    use std::fmt::Write as _;

    fn identifier(input: &[u8]) -> String {
        let mut value = String::from("sha256:");
        for byte in input {
            write!(value, "{byte:02x}").unwrap();
        }
        value
    }

    #[test]
    fn stored_identity() {
        let empty = Sha256::digest(b"");
        assert_eq!(
            identifier(&empty),
            "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        for byte in u8::MIN..=u8::MAX {
            let encoded = identifier(&[byte]);
            let pair = encoded.strip_prefix("sha256:").unwrap();
            assert_eq!(pair.len(), 2);
            assert_eq!(u8::from_str_radix(pair, 16), Ok(byte));
            assert_eq!(pair.to_ascii_lowercase(), pair);
        }
    }

    #[cfg(feature = "legacy")]
    #[test]
    fn separate_generations_preserve_the_same_input() {
        for input in [b"".as_slice(), b"abc", b"abc\n", &[0, 255]] {
            let old = <old::Sha256 as old::Digest>::digest(input);
            assert_eq!(
                identifier(&Sha256::digest(input)),
                format!("sha256:{old:x}")
            );
        }
    }
}
