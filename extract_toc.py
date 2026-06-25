"""Extract and list TOC entries from PyInstaller exe."""
import struct
import sys
import zlib
import os
import marshal

EXE_PATH = r"C:\Users\pmeoyx\Desktop\CUPEC_Controller.exe"
OUT_DIR = r"C:\Users\pmeoyx\Desktop\CUPEC_Controller_extracted"

os.makedirs(OUT_DIR, exist_ok=True)

with open(EXE_PATH, "rb") as f:
    data = f.read()

# Look for CArchive magic markers
magic_list = [
    b'MEI\x0c\x0b\x0a\x0b\x0e',
    b'MEI\x0d\x0b\x0a\x0b\x0e',
    b'MEI\x0e\x0b\x0a\x0b\x0e',
    b'MEI\x0f\x0b\x0a\x0b\x0e',
    b'MEI\x10\x0b\x0a\x0b\x0e',
    b'MEI\x11\x0b\x0a\x0b\x0e',
    b'MEI\x12\x0b\x0a\x0b\x0e',
    b'MEI\x13\x0b\x0a\x0b\x0e',
]

found = False
for m in magic_list:
    pos = data.rfind(m)
    if pos != -1:
        print(f"Found magic {m!r} at offset {pos}")
        toc_off = pos + 8
        pkg_len = struct.unpack('!I', data[toc_off:toc_off+4])[0]
        toc_len = struct.unpack('!I', data[toc_off+4:toc_off+8])[0]
        pyvers = struct.unpack('!I', data[toc_off+8:toc_off+12])[0]
        pylen = struct.unpack('!I', data[toc_off+12:toc_off+16])[0]
        print(f"  Package len: {pkg_len}, TOC entries: {toc_len}, PyVer: {pyvers}, PyLen: {pylen}")
        
        # Parse TOC entries
        current = toc_off + 16
        entries = []
        for i in range(toc_len):
            if current + 13 > len(data):
                break
            esize = struct.unpack('!I', data[current:current+4])[0]
            epos = struct.unpack('!I', data[current+4:current+8])[0]
            cflag = struct.unpack('!I', data[current+8:current+12])[0]
            tc = data[current+12:current+13].decode('ascii', errors='replace')
            nend = data.find(b'\x00', current+13)
            if nend == -1:
                break
            name = data[current+13:nend].decode('utf-8', errors='replace')
            dend = data.find(b'\x00', nend+1)
            if dend == -1:
                dend = nend + 1
            entries.append({'name': name, 'pos': epos, 'size': esize, 'compressed': cflag, 'tc': tc})
            current = dend + 1
        
        found = True
        
        # Filter for Python source files
        py_entries = [e for e in entries if e['tc'] in 'sm' and e['name'].endswith('.pyc')]
        print(f"\nPython entries ({len(py_entries)}):")
        for e in py_entries:
            print(f"  [{e['tc']}] {e['name']} (size={e['size']}, pos={e['pos']}, compressed={e['compressed']})")
        
        # Extract all Python files
        for e in py_entries:
            try:
                raw = data[e['pos']:e['pos']+e['size']]
                if e['compressed'] == 1:
                    raw = zlib.decompress(raw)
                
                out_path = os.path.join(OUT_DIR, e['name'])
                out_dirname = os.path.dirname(out_path)
                if out_dirname:
                    os.makedirs(out_dirname, exist_ok=True)
                
                with open(out_path, 'wb') as f:
                    f.write(raw)
                
                # Try to get code object for inspection
                try:
                    code = marshal.loads(raw)
                    out_py = out_path[:-1]  # .pyc -> .py
                    # Write disassembled version
                    import dis
                    with open(out_py, 'w', encoding='utf-8') as f:
                        f.write(f"# Decompiled from {e['name']}\n")
                        f.write(f"# Co_names: {code.co_names}\n")
                        f.write(f"# Co_consts: {code.co_consts[:10]}\n")
                        f.write(f"# Co_varnames: {code.co_varnames}\n")
                        f.write(dis.Bytecode(code).dis())
                    print(f"    -> Disassembled to {out_py}")
                except Exception as ex:
                    print(f"    -> Saved .pyc only: {out_path} ({ex})")
            except Exception as ex:
                print(f"    ERROR: {e['name']}: {ex}")
        
        break

if not found:
    print("No CArchive magic found!")
