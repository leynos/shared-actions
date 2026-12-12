//! Binary entrypoint for `rust-toy-app`.
use rust_toy_app::cli::Cli;
use clap::Parser;

/// Print the greeting produced by the parsed command line.
fn main() {
    let cli = Cli::parse();
    println!("{}", cli.run());
}
