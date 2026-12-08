"""High-speed streaming single- and multi-algorithm hashing for DIT offloads."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

try:
    import xxhash  # type: ignore
except ImportError:  # pragma: no cover
    xxhash = None

try:
    import blake3  # type: ignore
except ImportError:  # pragma: no cover
    blake3 = None


@dataclass(frozen=True)
class HashAlgorithmInfo:
    key: str
    display_name: str
    ascmhl_tag: Optional[str]      # Official ASC MHL v2.0 XML tag if standardized
    legacy_mhl_tag: Optional[str]  # Legacy MHL v1.1 tag
    speed_tier: str
    description: str
    available: bool


def _build_registry() -> Dict[str, HashAlgorithmInfo]:
    has_xx = xxhash is not None
    has_xx3 = has_xx and hasattr(xxhash, "xxh3_64")
    has_xx128 = has_xx and hasattr(xxhash, "xxh3_128")
    has_b3 = blake3 is not None

    return {
        "xxh64": HashAlgorithmInfo(
            key="xxh64",
            display_name="xxHash64 (ASC MHL Standard)",
            ascmhl_tag="xxh64",
            legacy_mhl_tag="xxhash64be",
            speed_tier="Ultra Fast",
            description="64-bit xxHash — industry standard for ASC MHL & fast cinema offloads.",
            available=has_xx,
        ),
        "xxh3_64": HashAlgorithmInfo(
            key="xxh3_64",
            display_name="XXH3-64 (Fastest xxHash)",
            ascmhl_tag="xxh3",
            legacy_mhl_tag=None,
            speed_tier="Blazing",
            description="Next-gen 64-bit XXH3 — SIMD accelerated, ASC MHL v2.0 native.",
            available=has_xx3,
        ),
        "xxh3_128": HashAlgorithmInfo(
            key="xxh3_128",
            display_name="XXH3-128 (128-bit xxHash)",
            ascmhl_tag="xxh128",
            legacy_mhl_tag=None,
            speed_tier="Blazing",
            description="128-bit XXH3 — collision-resistant speed demon, ASC MHL v2.0 native.",
            available=has_xx128,
        ),
        "xxh32": HashAlgorithmInfo(
            key="xxh32",
            display_name="xxHash32",
            ascmhl_tag="xxh32",
            legacy_mhl_tag="xxhash",
            speed_tier="Ultra Fast",
            description="32-bit xxHash for legacy compatibility.",
            available=has_xx,
        ),
        "md5": HashAlgorithmInfo(
            key="md5",
            display_name="MD5 (Universal Standard)",
            ascmhl_tag="md5",
            legacy_mhl_tag="md5",
            speed_tier="Fast",
            description="128-bit MD5 — universally required by labs, studios, and VFX houses.",
            available=True,
        ),
        "blake3": HashAlgorithmInfo(
            key="blake3",
            display_name="BLAKE3 (Cryptographic SIMD)",
            ascmhl_tag="blake3",
            legacy_mhl_tag=None,
            speed_tier="Blazing",
            description="Modern cryptographic hash often faster than MD5 and competitive with xxHash.",
            available=has_b3,
        ),
        "blake2b": HashAlgorithmInfo(
            key="blake2b",
            display_name="BLAKE2b (Fast Cryptographic)",
            ascmhl_tag="blake2b",
            legacy_mhl_tag=None,
            speed_tier="Fast",
            description="Fast 512-bit cryptographic hash built into Python stdlib.",
            available=True,
        ),
        "sha1": HashAlgorithmInfo(
            key="sha1",
            display_name="SHA-1 (ASC MHL Standard)",
            ascmhl_tag="sha1",
            legacy_mhl_tag="sha1",
            speed_tier="Moderate",
            description="160-bit SHA-1 supported by ASC MHL v2.0 and legacy MHL v1.1.",
            available=True,
        ),
        "sha256": HashAlgorithmInfo(
            key="sha256",
            display_name="SHA-256 (Archival Crypto)",
            ascmhl_tag="sha256",
            legacy_mhl_tag="sha256",
            speed_tier="Moderate",
            description="256-bit cryptographic checksum for strict archival pipelines.",
            available=True,
        ),
    }


HASH_ALGORITHMS: Dict[str, HashAlgorithmInfo] = _build_registry()


def list_available_algorithms() -> List[HashAlgorithmInfo]:
    return [info for info in HASH_ALGORITHMS.values() if info.available]


def get_algorithm_info(key: str) -> HashAlgorithmInfo:
    if key not in HASH_ALGORITHMS:
        raise ValueError(f"Unsupported hash algorithm: {key}")
    info = HASH_ALGORITHMS[key]
    if not info.available:
        raise RuntimeError(
            f"Hash algorithm '{key}' is not installed. Run: pip install xxhash blake3"
        )
    return info


def create_hasher(key: str):
    """Instantiate a streaming hasher object with .update(bytes) and .hexdigest()."""
    get_algorithm_info(key)
    if key == "xxh64":
        return xxhash.xxh64()
    if key == "xxh3_64":
        return xxhash.xxh3_64()
    if key == "xxh3_128":
        return xxhash.xxh3_128()
    if key == "xxh32":
        return xxhash.xxh32()
    if key == "md5":
        return hashlib.md5()
    if key == "sha1":
        return hashlib.sha1()
    if key == "sha256":
        return hashlib.sha256()
    if key == "blake2b":
        return hashlib.blake2b()
    if key == "blake3":
        return blake3.blake3()
    raise ValueError(f"Unsupported hash algorithm: {key}")


class MultiHasher:
    """Computes one or more hash algorithms simultaneously in a single data pass."""

    def __init__(self, algorithms: Iterable[str]):
        unique_algos: List[str] = []
        for a in algorithms:
            if a and a not in unique_algos:
                unique_algos.append(a)
        if not unique_algos:
            unique_algos = ["xxh64"] if HASH_ALGORITHMS["xxh64"].available else ["md5"]
        self.algorithms: List[str] = unique_algos
        self._hashers = {algo: create_hasher(algo) for algo in self.algorithms}

    def update(self, data: bytes | memoryview) -> None:
        for h in self._hashers.values():
            h.update(data)

    def hexdigests(self) -> Dict[str, str]:
        return {algo: h.hexdigest() for algo, h in self._hashers.items()}


def hash_bytes(data: bytes, algorithm: str) -> str:
    h = create_hasher(algorithm)
    h.update(data)
    return h.hexdigest()


def hash_file(
    file_path: str | Path,
    algorithms: Iterable[str],
    chunk_size: int = 4 * 1024 * 1024,
    progress_callback: Optional[Callable[[int], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Dict[str, str]:
    """Stream-hash a file with one or more algorithms in a single read pass."""
    multi = MultiHasher(algorithms)
    path = Path(file_path)
    with path.open("rb") as fh:
        while True:
            if cancel_check and cancel_check():
                raise InterruptedError("Hashing cancelled")
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            multi.update(chunk)
            if progress_callback:
                progress_callback(len(chunk))
    return multi.hexdigests()


# SMPTE ST 2114 C4 ID helper (used in ASC MHL v2.0 ascmhl_chain.xml)
_C4_CHARSET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def compute_c4_id(data: bytes) -> str:
    """Compute a spec-compliant 90-character SMPTE ST 2114 C4 ID from raw bytes."""
    digest = hashlib.sha512(data).digest()
    value = int.from_bytes(digest, byteorder="big")
    encoded: List[str] = []
    while value > 0:
        value, rem = divmod(value, 58)
        encoded.append(_C4_CHARSET[rem])
    body = "".join(reversed(encoded)).rjust(88, "1")
    return "c4" + body


def compute_c4_file(file_path: str | Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha512()
    with Path(file_path).open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    value = int.from_bytes(h.digest(), byteorder="big")
    encoded: List[str] = []
    while value > 0:
        value, rem = divmod(value, 58)
        encoded.append(_C4_CHARSET[rem])
    body = "".join(reversed(encoded)).rjust(88, "1")
    return "c4" + body
