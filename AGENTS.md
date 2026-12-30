This is a Blood package (`package.blood` + `.blood` files).

Run `blood guide` for syntax/laws, `blood guide std` for typed stdlib signatures, and `blood guide list` for all topics.

Required local gates after edits:

```sh
blood test --engine vm
blood check
blood lint
```

Use `--engine vm` on machines whose Clang is older than 16; native tests and release builds require Clang 16+.

This repository is an original Blood rewrite of the public behavior of `charmbracelet/crush`. Do not vendor upstream Go code. Keep `docs/PARITY.md` current whenever behavior lands.
