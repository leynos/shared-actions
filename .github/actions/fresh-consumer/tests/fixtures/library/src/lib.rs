//! Fixture library.

/// The answer.
pub fn answer() -> u32 {
    42
}

/// The answer as digits.
#[cfg(feature = "digits")]
pub fn digits() -> String {
    itoa::Buffer::new().format(answer()).to_owned()
}
