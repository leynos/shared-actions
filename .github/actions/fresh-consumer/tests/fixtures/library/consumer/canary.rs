//! Canary for the default and no-default-features selections.

fn main() {
    assert_eq!(fresh_consumer_fixture::answer(), 42);
}
