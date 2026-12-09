//! Hamming distances between hex frame hashes.
//!
//! Frame dedup and recording alignment compare every new hash against the
//! ones already kept; in Python that is an `int(h, 16)` parse per comparison.

/// Parse a hex hash of up to 128 bits; `None` for anything that is not hex.
pub fn parse_hex(hash: &str) -> Option<u128> {
    if hash.is_empty() || hash.len() > 32 {
        return None;
    }
    u128::from_str_radix(hash, 16).ok()
}

/// Distance from `probe` to each of `others`; an unparseable pair counts as
/// maximally different rather than identical.
pub fn hamming_many(probe: &str, others: &[&str]) -> Vec<u32> {
    let Some(p) = parse_hex(probe) else {
        return vec![128; others.len()];
    };
    others
        .iter()
        .map(|o| parse_hex(o).map_or(128, |q| (p ^ q).count_ones()))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn distances_count_differing_bits() {
        assert_eq!(hamming_many("ff00", &["ff00", "ff01", "00ff"]), vec![0, 1, 16]);
    }

    #[test]
    fn garbage_is_maximally_different() {
        assert_eq!(hamming_many("zz", &["00"]), vec![128]);
        assert_eq!(hamming_many("00", &["not hex"]), vec![128]);
    }
}
