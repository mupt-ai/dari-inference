# Dari Inference

A Metal inference engine for Apple Silicon. Serves Inkling 2 Mini with the official Thinking Machines weights, and Qwen4-35B-A3B, over an OpenAI-compatible HTTP API, with speculative decoding and prefix caching.

The [Dari CLI](https://github.com/mupt-ai/dari) uses it for `--local` launches, but the engine needs nothing from Dari.

## Quick Start

Requires an Apple Silicon Mac and [uv](https://docs.astral.sh/uv/).

```sh
./dari-inference install   # Once: install the runtime and fetch the weights
./dari-inference           # Serve on http://127.0.0.1:8081
```

```sh
curl http://127.0.0.1:8081/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"inkling-2-mini","messages":[{"role":"user","content":"What is 8 times 7?"}]}'
```

The server is unauthenticated and takes one chat at a time. Keep it on loopback.

## Commands

```sh
./dari-inference list                  # Supported models and which are installed
./dari-inference pull inkling-2-mini   # Fetch the weights
./dari-inference show inkling-2-mini   # Inspect the weights and model limit
./dari-inference run inkling-2-mini    # Serve in the foreground
```

Options: `--port`, `--context-window` (default 50,000 tokens including output), `--snapshot /path/to/checkpoint` for a local checkpoint. Starting never installs anything.

## API

- `POST /v1/chat/completions`: streaming or not, with function tools and image input.
- `POST /v1/completions`: continues text you have already rendered with the chat template, so engines can be compared on identical tokens. Text only, no tools.
- `GET /v1/models`

## Docs

- [Serving details](docs/serving.md): tools, images, sampling, caching, speculative decoding, and what differs for Qwen4-35B-A3B
- [Benchmarks](benchmarks/README.md) and [official-weight results](benchmarks/results/official-weights.md)
- [Engine internals](INDEPENDENT.md) and [optimization walkthrough](docs/explainer/README.md)
- [Adding a model](docs/adding-a-model.md)
- [Official checkpoint](https://huggingface.co/thinkingmachines/Inkling-2-Mini/tree/c9d028302cd0f035fdf8e7e91f089a4ce94d2195)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Pull requests are welcome.

## License

[Apache-2.0](LICENSE)
