FROM rust:1.82-bookworm

ENV PYTHONUNBUFFERED=1 \
    VIRTUAL_ENV=/opt/venv \
    NODE_VERSION=20.x \
    PATH="/opt/venv/bin:/root/.cargo/bin:${PATH}"

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    gnupg \
    python3 \
    python3-pip \
    python3-venv \
    && curl -fsSL https://deb.nodesource.com/setup_${NODE_VERSION} -o /tmp/nodesource.sh \
    && bash /tmp/nodesource.sh \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -f /tmp/nodesource.sh \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv "$VIRTUAL_ENV"

WORKDIR /opt/sbml-wasm-builder

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

RUN curl https://rustwasm.github.io/wasm-pack/installer/init.sh -sSf | sh

COPY . .

RUN chmod +x /opt/sbml-wasm-builder/build_wasm.sh /opt/sbml-wasm-builder/scripts/sbml2wasm.py \
    && ln -sf /opt/sbml-wasm-builder/scripts/sbml2wasm.py /usr/local/bin/sbml2wasm

WORKDIR /workspace

ENTRYPOINT ["sbml2wasm"]
