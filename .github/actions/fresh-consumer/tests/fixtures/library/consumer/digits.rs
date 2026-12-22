//! Canary for the `digits` feature set.

fn main() {
    assert_eq!(fresh_consumer_fixture::digits(), "42");
}
