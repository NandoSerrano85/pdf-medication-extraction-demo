# syntax=docker/dockerfile:1
#
# The embedding service: a small open model that turns a passage or a
# question into a list of numbers, so the review app can find the passage
# that means what a question asks even when the words differ
# (src/medextract/assistant.py). It runs on a processor.
#
# bge-small-en-v1.5 (MIT), 8-bit, a 37 MB file, fetched while the image is
# built and checked against its hash. The README has the
# measurements behind this choice.

FROM ghcr.io/ggml-org/llama.cpp:server@sha256:1643806f19c11bb7fbc84716d09ca3a7ee66b39b944e53d05e84e7e8d04340c6 AS fetch
ARG MODEL_URL=https://huggingface.co/CompendiumLabs/bge-small-en-v1.5-gguf/resolve/main/bge-small-en-v1.5-q8_0.gguf
ARG MODEL_SHA256=ec38e8da142596baa913124ae50550de284b6916bf59577ef2f0cb9660c2f514
ADD --checksum=sha256:${MODEL_SHA256} ${MODEL_URL} /fetched/model.gguf
# The mode is set here and the copy below keeps it (see docker/llm).
RUN chmod 755 /fetched && chmod 444 /fetched/model.gguf

FROM ghcr.io/ggml-org/llama.cpp:server@sha256:1643806f19c11bb7fbc84716d09ca3a7ee66b39b944e53d05e84e7e8d04340c6
COPY --from=fetch /fetched/ /srv/model/

# llama-server reads its settings from these.
#   EMBEDDINGS 1    serve /v1/embeddings and nothing that writes text
#   CTX_SIZE 512    the most this model reads at once; a passage is about 60 words
# Give this service no public address.
ENV LLAMA_ARG_MODEL=/srv/model/model.gguf \
    LLAMA_ARG_ALIAS=bge-small-en-v1.5 \
    LLAMA_ARG_EMBEDDINGS=1 \
    LLAMA_ARG_HOST=:: \
    LLAMA_ARG_PORT=8080 \
    LLAMA_ARG_THREADS=1 \
    LLAMA_ARG_N_PARALLEL=1 \
    LLAMA_ARG_CTX_SIZE=512 \
    LLAMA_ARG_NO_WEBUI=1 \
    HOME=/tmp
# The same entry point as the model service (docker/llm/serve.sh). With
# MODEL_STORE_URL set to the bucket plus a folder of its own, for example
# https://<account>.r2.cloudflarestorage.com/<bucket>/embed, a tuned
# embedding file published there with scripts/publish_model.sh replaces the
# built-in one without a rebuild. Without it, the built-in file, as before.
COPY docker/llm/store.sh docker/llm/serve.sh /srv/bin/
ENTRYPOINT ["/bin/bash", "/srv/bin/serve.sh"]
USER 65534:65534
EXPOSE 8080
