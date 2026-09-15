# v17 Certification Framework v2

This is an independent methods branch, not a rescue of v14, v15, or v16.

Every real, random, null, and no-edge world executes the same fixed-budget search. A null world is not a re-score of an existing champion. It must produce its own population, mutations, crossovers, selection, and validation result. The complete world record must include evaluation count, seed, transform hash, selected candidate, validation candidate, and terminal status.

The 500 circular and 500 within-month worlds are fixed before search. No interim p-value, confidence interval, or observed score may change the world count. The binding family is the worse family. A candidate must pass both families at p < .02 and must not cause a material false-king rate in 100 iid no-edge worlds.

The generation ledger is a governance control, not a claim that repeated generations are independent evidence. A STOP_GENERATION state is terminal. Restart requires a new preregistration plus a human-review artifact naming the reason, changed code, and new evidence boundary.

Mechanism review is blinded to performance. It asks whether the frozen DNA implies a plausible causal market mechanism and names a falsification test before seeing scores.

The executable v17 path freezes one primary real seed (`real:0000`) before any
result exists. The other eleven real seeds are robustness diagnostics and may
not be searched for the best real result. Each world records the hash of the
actual outcome mapping and the exact number of charged Train metric calls.
Train creates the hall of fame, Selection freezes exactly one candidate, and
Validation evaluates that frozen candidate. Validation is forbidden from
choosing among candidates.

The equal-budget random baseline draws 3,840 independent genomes and uses the
same Selection and Validation gates. One hundred no-edge worlds independently
permute outcomes within each locked partition and measure the full False King
Rate: fixed gate pass plus both empirical null p-values below 0.02.

`scripts/v17_live_observer.py` tails append-only engine event files every 150 ms
and serves them over loopback SSE. The page shows islands, organisms, DNA,
birth/mutation/crossover/death/migration, frozen-candidate metrics, and sampled
Validation trades. It runs without an AI relay and is excluded from the
certification decision.

The v14 Final artifact is permanently excluded. The new Final remains unread during development and can be opened only once after all development, null, fake-world, and blinded-review gates pass.

