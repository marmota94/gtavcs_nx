"""Exercise the trial Switch block storage against fresh vectors without a disc or GPU."""
from pathlib import Path
import subprocess
import sys
import tempfile

source = (Path(sys.argv[1]) / "third_party/PS2Recomp/ps2xRuntime/src/lib/gs/gs_hw.cpp").read_text()
assert source.count("recycleBlocks(u.blocks);") == 2
for part in source.split("recycleBlocks(u.blocks);")[:2]:
    assert "--m_blockPending[b];" in part[-240:]

# Compile the actual pool and the list construction from deferUpload, including sort and unique.
pool = source[source.index("std::vector<std::vector<uint16_t>> m_uploadBlockPool"):source.index("        void retire(PendingUpload")].split("#endif")[0]
start = source.index("if (!m_uploadBlockPool.empty()")
fill = source[start:source.index("            const uint64_t id =", start)]
program = """
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <set>
#include <vector>
using Blocks = std::vector<uint16_t>;
struct Upload { Blocks blocks; uint32_t live; };
""" + pool + """
Upload make(const Blocks &m_scratchTouched) {
    Upload pu;
#ifdef __SWITCH__
""" + fill + """
    return pu;
}
int main() {
    Blocks seed(256, 7);
    auto *address = seed.data();
    recycleBlocks(seed);
    auto first = make({6, 3, 6});
    assert(first.blocks.data() == address);
    auto second = make({2, 5});
    assert(first.blocks == Blocks({3, 6}) && first.live == 2);
    recycleBlocks(first.blocks);
    assert(second.blocks == Blocks({2, 5}));
    for (int i = 0; i < 300; ++i) {
        Blocks list(256, 42);
        recycleBlocks(list);
    }
    assert(m_uploadBlockPool.size() == 256);
    unsigned reused = 0;
    for (unsigned n = 0; n < 4096; ++n) {
        Blocks input;
        for (unsigned j = 0; j < n % 300; ++j) input.push_back((n + j * 7) % 119);
        const std::set<uint16_t> expected(input.begin(), input.end());
        auto count = m_uploadBlockPool.size();
        auto u = make(input);
        assert(u.live == expected.size() && u.blocks == Blocks(expected.begin(), expected.end()));
        reused += count - m_uploadBlockPool.size();
        recycleBlocks(u.blocks);
        assert(m_uploadBlockPool.size() == 256);
    }
    auto last = make({4});
    Blocks oversized(257);
    recycleBlocks(oversized);
    assert(m_uploadBlockPool.size() == 255 && oversized.size() == 257);
    assert(reused == (4096 / 300) * 257 + (4096 % 300));
}
"""
with tempfile.TemporaryDirectory() as folder:
    exe = Path(folder) / "check"
    subprocess.run(["g++", "-std=c++20", "-D__SWITCH__", "-fsanitize=address,undefined", "-no-pie",
                    "-x", "c++", "-", "-o", exe], input=program, text=True, check=True)
    subprocess.run([exe], check=True)
print("PASS 4096 upload lists, order, live counts, independent ownership, reuse and pool bounds")
