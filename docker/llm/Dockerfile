# syntax=docker/dockerfile:1
#
# The model service: a small open language model behind the chat API that
# llama.cpp, Ollama and most model servers share. The review app asks it
# questions about a packet (src/medextract/assistant.py). It runs on a
# processor, with no graphics card.
#
# The model file is fetched while the image is built and checked against its
# hash, so the running container needs no outbound network and always serves
# the same file. Qwen3.5 2B (Apache 2.0), 4-bit, about 1.3 GB.
#
# To serve another model, build with MODEL_URL and MODEL_SHA256 set and
# change LLAMA_ARG_ALIAS. The README has the measurements
# behind this choice.

FROM ghcr.io/ggml-org/llama.cpp:server@sha256:1643806f19c11bb7fbc84716d09ca3a7ee66b39b944e53d05e84e7e8d04340c6 AS fetch
ARG MODEL_URL=https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_K_M.gguf
ARG MODEL_SHA256=aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223
ADD --checksum=sha256:${MODEL_SHA256} ${MODEL_URL} /fetched/model.gguf
# A fetched file is readable by root alone, and not every builder honours
# --chmod on a fetched file (the first two builds on Railway could not open
# it). The mode is set here and the copy below keeps it.
RUN chmod 755 /fetched && chmod 444 /fetched/model.gguf

FROM ghcr.io/ggml-org/llama.cpp:server@sha256:1643806f19c11bb7fbc84716d09ca3a7ee66b39b944e53d05e84e7e8d04340c6
COPY --from=fetch /fetched/ /srv/model/

# llama-server reads its settings from these. Any of them can be changed on
# the host without rebuilding.
#   HOST "::"       listen on the private network, IPv6 and IPv4
#   THREADS 2       match the processors the service is given
#   CTX_SIZE 4096   a question with its passages is under 1,000 tokens
#   N_PARALLEL 1    one question at a time, which is all the app sends
# Set LLAMA_API_KEY to make the server ask for a key (the app sends
# MEDEXTRACT_ASSISTANT_KEY). Give this service no public address.
ENV LLAMA_ARG_MODEL=/srv/model/model.gguf \
    LLAMA_ARG_ALIAS=qwen3.5-2b \
    LLAMA_ARG_HOST=:: \
    LLAMA_ARG_PORT=8080 \
    LLAMA_ARG_THREADS=2 \
    LLAMA_ARG_CTX_SIZE=4096 \
    LLAMA_ARG_N_PARALLEL=1 \
    LLAMA_ARG_NO_WEBUI=1 \
    HOME=/tmp
# serve.sh starts llama-server. With MODEL_STORE_URL (and its key) set, it
# serves the model named in a private bucket instead of the built-in one and
# switches when a new one is published; see serve.sh and
# docs/tuning.md. Without them it is the built-in model, as
# before. Give it a disk at /data for MODEL_DIR so a restart does not download
# the file again.
COPY docker/llm/store.sh docker/llm/serve.sh /srv/bin/
ENTRYPOINT ["/bin/bash", "/srv/bin/serve.sh"]
# Answer straight away instead of writing out reasoning first.
CMD ["--reasoning-budget", "0"]
USER 65534:65534
EXPOSE 8080
