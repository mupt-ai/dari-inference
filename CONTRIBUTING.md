# Contributing

Pull requests are welcome: new kernels, faster paths, new models, fixes.

## Local Development

On an Apple Silicon Mac with `uv`, from the repository root:

```bash
uv venv --python 3.12 && uv pip install -e .
.venv/bin/python -m unittest discover -s tests
```

Tests that need the model skip without it. To run them, point
`INKLING_ENGINE_SNAPSHOT` (and `INKLING_SNAPSHOT`, for the tokenizer tests) at
a local checkpoint, for example the one `./dari-inference install` fetched.

A speed claim needs a measurement: follow the [benchmark protocols](benchmarks/README.md)
and include the numbers, the chip, and the memory in the pull request.

## Sign Your Commits

Every commit must be signed off (`git commit -s`), certifying the
[Developer Certificate of Origin](https://developercertificate.org/). CI checks
it; `git rebase --signoff main` fixes a branch that missed it.

## How Changes Land

This repository is published from Dari's private monorepo, so pull requests are
not merged here. A maintainer reviews yours on GitHub. Once it is approved,
they apply your commits to the monorepo and close the pull request. The change
reaches `main` here once it merges there, credited to you.

Releases share the [Dari CLI](https://github.com/mupt-ai/dari)'s version: each
`vX.Y.Z` tag is the engine that CLI release installs.

## License

Contributions are licensed under [Apache-2.0](LICENSE).
