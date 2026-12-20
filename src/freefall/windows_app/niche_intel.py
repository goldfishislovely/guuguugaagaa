"""Live Hacker News (YC), arXiv CS, Wikipedia & 60+ hyper-niche engineering intelligence engine."""

from __future__ import annotations

import json
import random
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from .settings import data_dir


@dataclass(frozen=True)
class NicheFact:
    source: str  # "HN" | "ARXIV" | "WIKI" | "VAULT"
    title: str
    text: str
    url: str = ""


CURATED_NICHE_VAULT: list[tuple[str, str]] = [
    ("ASML EUV Tin Plasma", "ASML's EUV lithography fires two laser pulses at 50,000 molten tin droplets per second inside vacuum — the first flattens the droplet into a disc, the second vaporizes it into 13.5 nanometer extreme-ultraviolet light."),
    ("Windows 15.625 ms Clock", "Windows defaults its system timer tick to 15.625 milliseconds, or 64 Hz. Calling timeBeginPeriod(1) drops it to 1 millisecond, which is the secret behind jitter-free 120 Hz cursor gliding and audio scheduling."),
    ("x86 MOV Turing-Completeness", "Stephen Dolan proved in 2013 that the single x86 MOV instruction — with zero jumps, zero arithmetic, and zero branches — is Turing-complete. Someone even built a C compiler emitting nothing but MOV."),
    ("TCP Nagle + Delayed ACK", "Combine Nagle's algorithm with TCP Delayed ACK and small sequential writes silently stall for 40 to 200 milliseconds each. Disabling Nagle via TCP_NODELAY instantly eliminates that phantom lag."),
    ("Apollo 11 Error 1202", "Seconds before the lunar landing, Apollo 11's Guidance Computer hit an executive overflow — error 1202. Margaret Hamilton's priority scheduler gracefully dropped low-priority radar jobs and saved the touchdown."),
    ("GPS Relativity Offset", "GPS satellites experience stronger time dilation from weaker gravity (+45.8 microseconds/day) than slowdown from orbital speed (-7.2 microseconds/day). Without correcting that +38.6 microseconds daily, navigation drifts by 10 kilometers every day."),
    ("SQLite Aviation Testing", "SQLite is roughly 150,000 lines of C, guarded by over 90 million lines of test code achieving 100% MC/DC branch coverage — the same rigorous standard required for commercial avionics."),
    ("Quake III 0x5f3759df", "The famous fast inverse square root constant 0x5f3759df treats an IEEE-754 float's raw bits as a scaled logarithm, computing 1/sqrt(x) with an integer shift, subtraction, and one Newton-Raphson step."),
    ("Rowhammer Capacitor Bleed", "Rapidly reading one DRAM row thousands of times leaks tiny electrical charges into adjacent rows — flipping bits in memory owned by another process without ever writing to it."),
    ("Intel ME Ring -3", "Modern Intel CPUs embed a tiny separate processor running MINIX 3 inside the chipset at privilege ring minus three — below the OS kernel and even below the hypervisor."),
    ("UTF-8 Ken Thompson Design", "Ken Thompson sketched UTF-8 on a New Jersey diner placemat in 1992 so ASCII remained untouched, byte streams self-synchronized on errors, and lexicographic sorting stayed identical to code-point order."),
    ("Branchless Min/Max", "On superscalar CPUs, a mispredicted branch flushes roughly 15 to 20 pipeline cycles. Replacing a data-dependent `if` with bitwise arithmetic or CMOV often triples tight-loop throughput."),
    ("Cosmic Ray Bit Flips", "In 2003, a Belgian election machine mysteriously gave a candidate exactly 4,096 extra votes — the signature of a single cosmic ray flipping bit twelve in unshielded RAM."),
    ("POSIX Hardlinks vs Inodes", "On Linux and NTFS, a filename is just a pointer to an inode or MFT entry. Removing a file only decrements its link count; the bytes stay alive until the last open file handle closes."),
    ("IEEE 754 Negative Zero", "Floating-point math quietly carries both +0.0 and -0.0. They compare equal, yet 1.0 / +0.0 yields +infinity while 1.0 / -0.0 yields -infinity — breaking naive sign-sensitive code."),
    ("BGP Trust Model", "The global internet's backbone routing protocol, BGP, originally ran purely on mutual trust — a single typo at a regional ISP has repeatedly siphoned half of YouTube's or Cloudflare's traffic."),
    ("False Sharing on Cache Lines", "Two CPU threads updating completely unrelated integers that happen to sit inside the same 64-byte cache line thrash the L1/L2 coherency protocol and can slow multi-core code by 10x."),
    ("L2 Cache vs Main RAM", "If an L1 cache hit took one second, accessing main DRAM would feel like roughly four minutes, and waiting on a spinning hard drive would feel like several months."),
    ("CRC vs Cryptographic Hash", "CRC-32 is blazingly fast at catching accidental burst noise on wires, but trivial to forge intentionally because it is mathematically linear over GF(2)."),
    ("Spectre Speculative Cache", "Spectre doesn't break memory permissions directly; it tricks the CPU into speculatively executing a forbidden read, leaving its secret value encoded as timing differences inside the shared cache."),
    ("JPEG 8x8 DCT Blocks", "JPEG throws away high-frequency color detail far more aggressively than brightness (4:2:0 chroma subsampling) because the human retina has vastly more luminance rods than color cones."),
    ("Git Content-Addressable DAG", "Git never stores diffs at the core — every commit points to a complete snapshot tree of SHA-hashed blobs, and diffs are computed lazily only when you ask to see them."),
    ("HTTP/2 Head-of-Line Blocking", "HTTP/2 fixed HTTP/1.1 browser stalls by multiplexing streams over one TCP connection, yet a single dropped packet still pauses every stream — the exact reason HTTP/3 moved to UDP-based QUIC."),
    ("NVMe 64k Command Queues", "Legacy SATA capped command depth at a single queue of 32 slots. NVMe maps directly over PCIe with up to 65,535 queues of 65,535 commands each — one per CPU core."),
    ("Bit-Reversal FFT Butterflies", "The Cooley-Tukey Fast Fourier Transform slashes signal-analysis complexity from O(N^2) to O(N log N) by exploiting roots-of-unity symmetry — effectively running half of modern audio, video, and Wi-Fi."),
    ("Power-of-Two Modulo Trick", "Dividing integers on a CPU is orders of magnitude slower than bitwise AND. That's why ring buffers, hash tables, and game engines obsess over power-of-two capacities: `x % N` becomes `x & (N - 1)`."),
    ("Subnormal Float Slowdown", "Tiny IEEE-754 numbers close to zero drop into 'denormal' mode, which can trigger microcode assists 100x slower than normal math — audio DSP engines flush them to zero with FTZ/DAZ flags."),
    ("Write-Ahead Logging (WAL)", "Databases survive sudden power loss by appending mutations to a sequential log first and updating B-trees lazily. Sequential disk writes outpace random seeks by orders of magnitude."),
    ("Bloom Filter Guarantees", "A Bloom filter uses tiny bit arrays and multiple hashes to answer 'definitely not in set' with zero false negatives, trading a tunable false-positive rate for gigantic memory savings."),
    ("SIMD Vector Lanes", "AVX2 registers process eight 32-bit floats in a single clock cycle, and AVX-512 doubles that to sixteen — the quiet workhorse behind fast image resizing, audio DSP, and quantized AI inference."),
    ("DNS TTL Pinning Traps", "Short DNS TTLs aid fast failover, yet misbehaving resolvers routinely cache records longer than asked, creating ghost outages hours after you swear the migration finished."),
    ("Leap Second Outages", "UTC occasionally inserts a 61st second (`23:59:60`) to match Earth's uneven spin. Linux and cloud providers invented 'leap smear' after raw leap seconds crashed major platforms mid-flight."),
    ("Zero-Copy Sendfile", "Normally serving a file copies bytes from disk to kernel space, to user space, back to kernel space, and finally to the NIC. `sendfile()` bypasses user space entirely for near wire-speed throughput."),
    ("Memory-Mapped I/O", "Mapping a multi-gigabyte file with `mmap` lets the OS virtual-memory pager stream only touched 4 KB pages on demand — making huge neural-network weight files open almost instantaneously."),
    ("PID 1 Zombie Reaping", "On Unix, PID 1 inherits every orphaned child process. Containers that run bare scripts as PID 1 silently accumulate zombie entries until the entire process table fills up."),
    ("XOR Swap Register Relic", "The classic `a ^= b; b ^= a; a ^= b` swap fails disastrously when `a` and `b` alias the same memory address, turning both into zero — modern compilers prefer a temporary register anyway."),
    ("Hyperbolic Audio Hearing", "Human loudness perception is logarithmic, not linear. Doubling acoustic amplitude only sounds modestly louder, which is why audio meters measure in decibels (dB)."),
    ("Nyquist-Shannon Limit", "To capture any sound frequency faithfully without aliasing ghosts, you must sample strictly faster than twice that frequency — explaining why 44.1 kHz covers human hearing up to 20 kHz."),
    ("Quaternion Gimbal Lock", "Euler angles (yaw, pitch, roll) collapse two axes into one at ±90° pitch, losing a degree of freedom. Unit quaternions rotate smoothly in 4D without ever locking up."),
    ("Minimum-Jerk Trajectories", "Biomechanics studies show humans move their hands along quintic minimum-jerk paths `t^3(6t^2 - 15t + 10)` — starting from zero velocity and acceleration, gliding effortlessly to rest."),
    ("Win32 WDA_EXCLUDEFROMCAPTURE", "Setting `SetWindowDisplayAffinity(hwnd, 0x11)` tells Windows DWM to keep a floating HUD crisp on your physical monitor while hiding it completely from screenshots and AI vision streams."),
    ("UIPI Privilege Wall", "Windows User Interface Privilege Isolation silently blocks `SendInput` from standard apps targeting elevated Admin windows — a security moat protecting UAC and Task Manager."),
    ("Amdahl's Parallel Ceiling", "If just 5% of a program is strictly serial, Amdahl's law caps your maximum theoretical speedup at 20x — even with a million CPU cores."),
    ("Consistent Hashing Rings", "Standard `hash(key) % N` invalidates almost every cache key when one server dies. Consistent hashing places nodes on a circular ring so only `1/N` of keys migrate."),
    ("Huffman Prefix Codes", "Because no Huffman code is a prefix of another, compressed bitstreams can be decoded instantaneously bit by bit without needing delimiters between symbols."),
    ("Kalman Filter Fusion", "Apollo guidance, drones, and noisy sensors fuse uncertain predictions with jittery measurements through a Kalman filter — weighting whichever source currently carries lower variance."),
    ("Gray Code Encoders", "Mechanical rotary encoders use Gray code so adjacent positions differ by only one single bit, eliminating phantom spikes while transitioning across multiple contacts simultaneously."),
    ("Copy-on-Write Forking", "Unix `fork()` looks expensive, yet shares every read-only memory page between parent and child until either side writes a byte — enabling instant snapshots in Redis and browsers."),
    ("Entropy Pool Starvation", "Freshly booted headless devices without mice, keyboards, or spinning disks once stalled indefinitely reading `/dev/random` until modern kernels switched to CRNG fast initialization."),
    ("Shannon Channel Capacity", "Claude Shannon proved every noisy channel has a hard mathematical speed limit `B log2(1 + S/N)` bits per second. Modern LDPC and Turbo codes operate right against that theoretical ceiling."),
    ("Virtual Memory Overcommit", "Operating systems routinely promise applications more RAM than physically exists, betting they won't touch every allocated page at once — until the OOM killer knocks."),
    ("IEEE 802.11 RTS/CTS", "When two Wi-Fi laptops can't hear each other behind a wall (the hidden-node problem), tiny Request-to-Send and Clear-to-Send frames reserve airtime to prevent constant collisions."),
    ("Reed-Solomon Erasure Coding", "CDs, QR codes, and deep-space probes reconstruct missing chunks using polynomial oversampling over finite fields — letting a scratched QR code scan cleanly with 30% gone."),
    ("Ed25519 Deterministic Nonces", "Older ECDSA implementations leaked private keys whenever a random nonce repeated — famously cracking the PlayStation 3. Ed25519 derives nonces deterministically from the message and secret."),
    ("C++ SSO Optimization", "Most standard libraries stuff strings shorter than ~15 to 22 bytes directly inside the string struct itself (Small String Optimization), skipping heap allocation completely."),
    ("Tail Call Optimization", "When a function's very last action is calling another function, functional compilers reuse the exact same stack frame — turning deep recursion into an O(1)-memory loop."),
    ("Fused Multiply-Add (FMA)", "Modern FPUs compute `a * b + c` in one instruction with a single final rounding step, simultaneously running faster and with higher precision than separate multiply and add."),
    ("Pointer Provenance", "Compilers assume pointers forged out of raw integers cannot alias unrelated stack variables — subtle UB optimizations that can surprise even seasoned systems programmers."),
    ("Zero-Width Unicode Stego", "Invisible characters like U+200B (Zero-Width Space) survive copy-paste seamlessly, allowing text watermarks or covert data to hide inside seemingly plain sentences."),
    ("TCP BBR Congestion Control", "Traditional TCP interprets every dropped packet as a full pipe, slashing speed. Google's BBR models actual bottleneck bandwidth and round-trip time instead, thriving on lossy mobile links."),
    ("Floating-Point Kahan Sum", "Summing millions of tiny floats directly loses precision as small values vanish below the running total's exponent. Kahan summation tracks a tiny compensation term to preserve near-double accuracy."),
    ("SIMD UTF-8 Validation", "By encoding legal byte-transition lookup tables inside 16-byte SIMD shuffle masks, `simdjson` parses and validates gigabytes of UTF-8 JSON per second per CPU core."),
]


def _extract_domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
        return host.removeprefix("www.") or "news.ycombinator.com"
    except Exception:
        return "news.ycombinator.com"


class NicheIntelEngine:
    """Delivers live Hacker News (YC), arXiv CS, Wikipedia, and curated hyper-niche Ultron insights."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or data_dir()
        self.seen_path = self.root / "seen_intel.json"
        self._lock = threading.Lock()
        self._seen_hn: list[int] = []
        self._seen_vault: list[str] = []
        self._feed_cycle = 0
        self.last_fact: NicheFact | None = None
        self._load_seen()

    def _load_seen(self) -> None:
        if not self.seen_path.exists():
            return
        try:
            raw = json.loads(self.seen_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._seen_hn = [int(x) for x in (raw.get("hn") or [])][-300:]
                self._seen_vault = [str(x) for x in (raw.get("vault") or [])][-120:]
        except Exception:
            pass

    def _save_seen(self) -> None:
        try:
            self.seen_path.parent.mkdir(parents=True, exist_ok=True)
            self.seen_path.write_text(
                json.dumps({"hn": self._seen_hn[-300:], "vault": self._seen_vault[-120:]}, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    def next_vault_fact(self) -> NicheFact:
        with self._lock:
            seen = set(self._seen_vault)
            candidates = [item for item in CURATED_NICHE_VAULT if item[0] not in seen]
            if not candidates:
                self._seen_vault.clear()
                candidates = list(CURATED_NICHE_VAULT)
            title, body = random.choice(candidates)
            self._seen_vault.append(title)
            self._save_seen()
        fact = NicheFact(source="VAULT", title=title, text=body, url="")
        self.last_fact = fact
        return fact

    async def fetch_hacker_news_fact(self, client: httpx.AsyncClient | None = None) -> NicheFact | None:
        feeds = ("topstories.json", "beststories.json", "showstories.json")
        feed = feeds[self._feed_cycle % len(feeds)]
        self._feed_cycle += 1
        owns_client = client is None
        cli = client or httpx.AsyncClient(timeout=8.0, follow_redirects=True)
        try:
            resp = await cli.get(f"https://hacker-news.firebaseio.com/v0/{feed}")
            if resp.status_code != 200:
                return None
            ids = resp.json()
            if not isinstance(ids, list):
                return None
            with self._lock:
                seen = set(self._seen_hn)
            pick_ids = [int(i) for i in ids[:40] if isinstance(i, int) and int(i) not in seen]
            if not pick_ids:
                pick_ids = [int(i) for i in ids[:25] if isinstance(i, int)]
            random.shuffle(pick_ids)
            for item_id in pick_ids[:6]:
                ir = await cli.get(f"https://hacker-news.firebaseio.com/v0/item/{item_id}.json")
                if ir.status_code != 200:
                    continue
                item: dict[str, Any] = ir.json() or {}
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                score = int(item.get("score") or 0)
                comments = int(item.get("descendants") or 0)
                url = str(item.get("url") or f"https://news.ycombinator.com/item?id={item_id}")
                domain = _extract_domain(url)
                with self._lock:
                    if item_id not in self._seen_hn:
                        self._seen_hn.append(item_id)
                        self._save_seen()
                text = (
                    f"From Hacker News: '{title}' ({domain}, {score} points, {comments} comments)."
                )
                fact = NicheFact(source="HN", title=title, text=text, url=url)
                self.last_fact = fact
                return fact
            return None
        except Exception:
            return None
        finally:
            if owns_client:
                await cli.aclose()

    async def fetch_arxiv_fact(self, client: httpx.AsyncClient | None = None) -> NicheFact | None:
        owns_client = client is None
        cli = client or httpx.AsyncClient(timeout=8.0, follow_redirects=True)
        url = (
            "https://export.arxiv.org/api/query"
            "?search_query=cat:cs.OS+OR+cat:cs.AR+OR+cat:cs.PL+OR+cat:cs.CR"
            "&sortBy=submittedDate&sortOrder=descending&max_results=8"
        )
        try:
            resp = await cli.get(url)
            if resp.status_code != 200:
                return None
            root = ET.fromstring(resp.text)
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            entries = root.findall("atom:entry", ns)
            if not entries:
                return None
            entry = random.choice(entries)
            title = " ".join((entry.findtext("atom:title", default="", namespaces=ns) or "").split())
            summary = " ".join((entry.findtext("atom:summary", default="", namespaces=ns) or "").split())
            link = (entry.findtext("atom:id", default="", namespaces=ns) or "").strip()
            if not title:
                return None
            first_sent = summary.split(". ")[0].strip()
            if first_sent and not first_sent.endswith("."):
                first_sent += "."
            short_sum = first_sent[:140] + ("…" if len(first_sent) > 140 else "")
            text = f"Fresh off arXiv systems research: '{title}'. {short_sum}".strip()
            fact = NicheFact(source="ARXIV", title=title, text=text, url=link)
            self.last_fact = fact
            return fact
        except Exception:
            return None
        finally:
            if owns_client:
                await cli.aclose()

    async def fetch_wikipedia_fact(self, client: httpx.AsyncClient | None = None) -> NicheFact | None:
        owns_client = client is None
        cli = client or httpx.AsyncClient(timeout=8.0, follow_redirects=True)
        try:
            resp = await cli.get(
                "https://en.wikipedia.org/api/rest_v1/page/random/summary",
                headers={"User-Agent": "FreefallUltron/2.1 (local desktop assistant)"},
            )
            if resp.status_code != 200:
                return None
            data = resp.json() or {}
            title = str(data.get("title") or "").strip()
            extract = " ".join(str(data.get("extract") or "").split())
            page_url = str(((data.get("content_urls") or {}).get("desktop") or {}).get("page") or "")
            if not title or len(extract) < 40:
                return None
            first_sent = extract.split(". ")[0].strip()
            if not first_sent.endswith("."):
                first_sent += "."
            text = f"Obscure archive note — {first_sent[:200]}"
            fact = NicheFact(source="WIKI", title=title, text=text, url=page_url)
            self.last_fact = fact
            return fact
        except Exception:
            return None
        finally:
            if owns_client:
                await cli.aclose()

    async def next_fact(self, source: str = "auto") -> NicheFact:
        """Fetch the next insight: `auto` mixes live Hacker News (~50%), arXiv/Wiki (~20%), Vault (~30%)."""
        mode = (source or "auto").strip().lower()
        if mode in {"vault", "curated", "offline"}:
            return self.next_vault_fact()
        if mode in {"hackernews", "hn", "yc"}:
            fact = await self.fetch_hacker_news_fact()
            return fact or self.next_vault_fact()
        if mode == "arxiv":
            fact = await self.fetch_arxiv_fact()
            return fact or self.next_vault_fact()
        if mode in {"wikipedia", "wiki"}:
            fact = await self.fetch_wikipedia_fact()
            return fact or self.next_vault_fact()

        roll = random.random()
        if roll < 0.50:
            fact = await self.fetch_hacker_news_fact()
            if fact is not None:
                return fact
        elif roll < 0.62:
            fact = await self.fetch_arxiv_fact()
            if fact is not None:
                return fact
        elif roll < 0.72:
            fact = await self.fetch_wikipedia_fact()
            if fact is not None:
                return fact
        return self.next_vault_fact()
