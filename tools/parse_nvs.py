"""简易 NVS 二进制解析器，用于诊断 n4 NVS 是否真的写入了 ssid=red。"""
import sys

def main():
    if len(sys.argv) < 2:
        print("usage: parse_nvs.py <nvs.bin>")
        sys.exit(1)
    data = open(sys.argv[1], "rb").read()
    print(f"NVS dump size: {len(data)} bytes, pages: {len(data)//4096}")

    # 常量
    NVS_NS_MARKER = 0x40
    NVS_STRING = 0x21
    NVS_U8 = 0x1
    NVS_U16 = 0x2
    NVS_U32 = 0x4
    NVS_VAR_STRING = 0x41  # 变长字符串 (multi-page)
    NVS_BINARY = 0x12  # 二进制

    for page_idx in range(len(data) // 4096):
        page = data[page_idx*4096:(page_idx+1)*4096]
        if page[0:4] != b"NHVS":
            continue
        print(f"=== Page {page_idx} (pagestate={page[4]:02x}) ===")
        for i in range(32, len(page)-32, 32):
            e = page[i:i+32]
            ns = e[4]
            dt = e[5]
            span = e[6]
            chunk = e[7]
            key = e[8:24].rstrip(b"\x00").decode("ascii", errors="replace")
            val = e[24:32]
            if dt == 0xff and not key:
                continue
            if dt == NVS_NS_MARKER:
                print(f"  NAMESPACE ns_idx={ns} key={key!r}")
            elif dt == NVS_U8:
                print(f"  ns={ns} dt=u8 key={key!r} val={val[0]}")
            elif dt == NVS_U16:
                print(f"  ns={ns} dt=u16 key={key!r} val={int.from_bytes(val[:2],'little')}")
            elif dt == NVS_U32:
                print(f"  ns={ns} dt=u32 key={key!r} val={int.from_bytes(val[:4],'little')}")
            elif dt == NVS_STRING:
                print(f"  ns={ns} dt=string(inline) key={key!r} val={val!r}")
            elif dt == 0xff:
                print(f"  ns={ns} dt=EMPTY key={key!r}")
            else:
                print(f"  ns={ns} dt=0x{dt:02x} span={span} chunk={chunk} key={key!r} val_raw={val.hex()}")

    # 第二轮：找 string 引用的长字符串数据（在 entry 末尾或下一页）
    # NVS 用 0x21/0x41 + 后续 chunk entries 存长字符串
    print("\n=== 搜索所有 ASCII 3+ 字符字符串 ===")
    import re
    for m in re.finditer(rb"[\x20-\x7e]{3,}", data):
        s = m.group(0).decode("ascii", errors="replace")
        if len(s) >= 3:
            print(f"  off=0x{m.start():06x} str={s!r}")

if __name__ == "__main__":
    main()
