"""Extract Python source from PyInstaller PYZ archive."""
import struct
import zlib
import os
import marshal
import dis

EXE_PATH = r"C:\Users\pmeoyx\Desktop\CUPEC_Controller.exe"
OUT_DIR = r"C:\Users\pmeoyx\Desktop\CUPEC_Controller_extracted"

os.makedirs(OUT_DIR, exist_ok=True)

with open(EXE_PATH, "rb") as f:
    data = f.read()

# Find PYZ entries - look for the string "PYZ" followed by null and PYZ header
# Normal PYZ structure: PYZ\x00\xf3\r\r\n (magic for 3.13) + more bytes
pyz_start = data.find(b'PYZ\x00')
print(f"PYZ found at: {pyz_start}")

# The PYZ TOC is near the end of the file
# Let's look at the CArchive area more carefully
# TOC entries contain file paths like "app\main_window.pyc"
# These are stored as null-terminated strings

# Let's find all TOC entry file paths
target_paths = [
    b'app\\main_window.py',
    b'app\\main_window.pyc',
    b'app\\communication\\serial_comm.py',
    b'app\\communication\\serial_comm.pyc',
]

toc_entries = {}
for tp in target_paths:
    pos = data.find(tp)
    if pos != -1:
        print(f"Found '{tp.decode()}' at offset {pos}")
        # The TOC entry starts before the name
        # Format: [size:4][pos:4][compressed:4][typecode:1][name\x00]
        # So the start of the entry is: pos - 13 (4+4+4+1)
        entry_start = pos - 13
        if entry_start >= 0:
            esize = struct.unpack('!I', data[entry_start:entry_start+4])[0]
            epos = struct.unpack('!I', data[entry_start+4:entry_start+8])[0]
            cflag = struct.unpack('!I', data[entry_start+8:entry_start+12])[0]
            tc = chr(data[entry_start+12])
            nend = pos + len(tp)
            # Verify the null terminator
            assert data[nend:nend+1] == b'\x00', f"No null terminator at {nend}"
            # depends
            dend = data.find(b'\x00', nend+1)
            depends = data[nend+1:dend].decode('utf-8', errors='replace') if dend != -1 else ""
            
            print(f"  Entry: size={esize}, pos={epos}, compressed={cflag}, type='{tc}'")
            print(f"  Depends: '{depends}'")
            
            # Extract the actual data
            try:
                raw = data[epos:epos+esize]
                if cflag == 1:
                    raw = zlib.decompress(raw)
                
                out_path = os.path.join(OUT_DIR, tp.decode().replace('\\', os.sep))
                os.makedirs(os.path.dirname(out_path), exist_ok=True)
                with open(out_path, 'wb') as f:
                    f.write(raw)
                
                if out_path.endswith('.pyc'):
                    # Try to disassemble
                    try:
                        code = marshal.loads(raw)
                        out_py = out_path[:-1]
                        with open(out_py, 'w', encoding='utf-8') as f:
                            f.write(f"# Disassembled from {tp.decode()}\n\n")
                            f.write(f"# Constants:\n")
                            for i, c in enumerate(code.co_consts):
                                if isinstance(c, str) and len(c) < 200:
                                    f.write(f"#   [{i}] = {c!r}\n")
                                elif isinstance(c, (int, float)):
                                    f.write(f"#   [{i}] = {c}\n")
                            f.write(f"\n# Names: {code.co_names}\n")
                            f.write(f"# Varnames: {code.co_varnames}\n\n")
                            f.write("# Disassembly:\n")
                            for instr in dis.Bytecode(code):
                                f.write(f"{instr}\n")
                        print(f"    -> Disassembled to {out_py}")
                    except Exception as ex:
                        print(f"    -> Could not disassemble: {ex}")
                
                print(f"    -> Saved {len(raw)} bytes to {out_path}")
            except Exception as ex:
                print(f"    -> Error extracting: {ex}")

# Also try to find all .py/.pyc entries in the TOC
print("\n=== Scanning for all Python entries in TOC ===")
# Search for .py and .pyc patterns near the end of file
file_end = len(data)
# Search in last ~1MB for TOC entries  
search_start = max(0, file_end - 2000000)
search_data = data[search_start:]

# Look for patterns like null-terminated strings ending in .py or .pyc
import re
# Find all null-terminated strings
strings = []
i = 0
while i < len(search_data):
    if 32 <= search_data[i] < 127:
        start = i
        while i < len(search_data) and 32 <= search_data[i] < 127:
            i += 1
        if i < len(search_data) and search_data[i] == 0:
            s = search_data[start:i].decode('ascii', errors='replace')
            if (s.endswith('.py') or s.endswith('.pyc')) and len(s) > 5:
                strings.append((search_start + start, s))
    i += 1

for offset, s in sorted(strings, key=lambda x: x[1]):
    print(f"  {s} @ offset {offset}")
