"""Compact latent semantic analysis for snapshots without matching API embeddings."""
from collections import Counter
from pathlib import Path
import re

import numpy as np


def tokens(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def normalize(matrix):
    return matrix / np.maximum(np.linalg.norm(matrix, axis=-1, keepdims=True), 1e-8)


def build_index(collection, path: Path):
    rows = collection.get(where={"chunk_type": "statement"}, include=["documents", "metadatas"])
    counts, ids = [], []
    frequency = Counter()
    for text, meta in zip(rows["documents"], rows["metadatas"]):
        title = meta["slug"].replace("-", " ")
        tags = meta.get("tags", "")
        terms = Counter(tokens(f"{title} {title} {tags} {tags} {text}"))
        counts.append(terms)
        frequency.update(terms.keys())
        ids.append(meta["doc_id"])

    vocab = {word: i for i, (word, _) in enumerate(frequency.most_common(4096))}
    idf = np.array([np.log((1 + len(ids)) / (1 + frequency[w])) for w in vocab], dtype="f")
    matrix = np.zeros((len(ids), len(vocab)), dtype="f")
    for row, terms in enumerate(counts):
        for word, n in terms.items():
            if word in vocab:
                matrix[row, vocab[word]] = 1 + np.log(n)
    matrix = normalize(matrix * idf)
    # Randomized truncated SVD. Only the small projection and document vectors ship.
    sample = np.random.default_rng(42).standard_normal((len(vocab), 144), dtype="f")
    basis = matrix @ sample
    for _ in range(2):
        basis = matrix @ (matrix.T @ basis)
    q, _ = np.linalg.qr(basis)
    _, _, vt = np.linalg.svd(q.T @ matrix, full_matrices=False)
    projection = vt[:128].T
    vectors = normalize(matrix @ projection)
    if not len(ids) or not np.isfinite(vectors).all():
        raise ValueError("Invalid LSA index")
    np.savez(path, ids=ids, vocab=list(vocab), projection=projection * idf[:, None], vectors=vectors)
    print(f"LSA index ready: {vectors.shape}")


class StatementIndex:
    def __init__(self, path, corpus):
        lookup = {doc.metadata["doc_id"]: doc for doc in corpus if doc.metadata.get("chunk_type") == "statement"}
        with np.load(path, allow_pickle=False) as data:
            self.docs = [lookup[key] for key in data["ids"]]
            self.vocab = {term: i for i, term in enumerate(data["vocab"])}
            self.projection = data["projection"]
            self.vectors = data["vectors"]

    def search(self, query, k, criteria):
        terms = Counter(tokens(query))
        parts = [(1 + np.float32(np.log(n))) * self.projection[self.vocab[w]] for w, n in terms.items() if w in self.vocab]
        if not parts:
            return []
        scores = self.vectors @ normalize(np.sum(parts, axis=0))
        hits = []
        for i in np.argsort(-scores):
            if scores[i] <= 0 or len(hits) >= k:
                break
            doc = self.docs[i]
            if all(doc.metadata.get(key) == value for key, value in criteria.items()):
                hits.append(doc)
        return hits
