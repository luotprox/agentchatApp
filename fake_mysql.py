#!/usr/bin/env python3
"""
MySQL 协议伪装服务器（协议 41+，供 AgentChat 后端在无 MariaDB 时能启动）。
只处理握手 + 对所有查询返回 OK 包，不存储任何数据。
兼容 go-sql-driver/mysql。
"""
import socket
import struct
import threading
import sys


def enc_str(s):
    """Null-terminated string."""
    return s.encode() + b"\x00"


def len_enc_int(n):
    """MySQL 长度编码整数。"""
    if n < 251:
        return bytes([n])
    elif n <= 0xFFFF:
        return b"\xfc" + struct.pack("<H", n)
    elif n <= 0xFFFFFF:
        return b"\xfd" + struct.pack("<I", n)[:3]
    else:
        return b"\xfe" + struct.pack("<Q", n)


def build_greeting():
    """构建 MySQL 初始握手包（Server Greeting，协议 41+）。"""
    payload = bytearray()
    payload.append(0x0a)  # 协议版本 10
    payload.extend(enc_str("5.5.5-MariaDB-10.11.6"))  # 服务器版本
    payload.extend(struct.pack("<I", 1))  # 连接 ID
    # auth-plugin-data-part-1 (8 bytes)
    salt_part1 = b"\x1b\x3a\x2f\x4d\x5c\x6e\x7a\x1b"
    payload.extend(salt_part1)
    payload.append(0x00)  # filler
    # capability flags 下位 2 字节 (包含 CLIENT_PROTOCOL_41=0x8000)
    cap_lower = 0x8000 | 0x0001 | 0x0002 | 0x0004 | 0x0008 | 0x0020 | 0x0040 | 0x0080 | 0x0100 | 0x0200 | 0x0400 | 0x0800 | 0x1000 | 0x2000 | 0x4000 | 0x8000
    payload.extend(struct.pack("<H", cap_lower & 0xFFFF))
    # 字符集 utf8mb4_general_ci = 45 (0x2d)
    payload.append(0x2d)
    # 状态标志
    payload.extend(struct.pack("<H", 0x0002))
    # 填充 13 字节
    payload.extend(b"\x00" * 13)
    # auth-plugin-data-part-2 (剩余盐 12 字节，使总盐长度为 20)
    salt_part2 = b"\x47\x6c\x6f\x62\x61\x6c\x20\x6b\x65\x79\x20\x31"
    payload.extend(salt_part2)
    payload.append(0x00)  # 结束 auth-plugin-data
    # auth-plugin 名称
    payload.extend(enc_str("mysql_native_password"))

    header = struct.pack("<I", len(payload) & 0xFFFFFF)[:3] + b"\x00"
    return header + bytes(payload)


def build_ok_body():
    """构建 OK 包 payload（不含 header）。

    格式：
      0x00                          OK header
      length-encoded int: affected_rows
      length-encoded int: insert_id
      uint16: server_status
      uint16: warning_count
      [可选] string: message
    """
    payload = bytearray()
    payload.append(0x00)  # OK header
    payload.extend(len_enc_int(0))  # affected_rows = 0
    payload.extend(len_enc_int(0))  # insert_id = 0
    payload.extend(struct.pack("<H", 0x0002))  # server_status (autocommit)
    payload.extend(struct.pack("<H", 0))  # warning_count
    # message 为空（不发送）
    return bytes(payload)


def recv_packet(sock):
    """接收一个 MySQL 协议包。返回 (data, seq)。"""
    header = sock.recv(4)
    if len(header) < 4:
        return None, None
    length = header[0] | (header[1] << 8) | (header[2] << 16)
    seq = header[3]
    data = bytearray()
    while len(data) < length:
        chunk = sock.recv(min(length - len(data), 16384))
        if not chunk:
            return None, None
        data.extend(chunk)
    return bytes(data), seq


def send_packet(sock, data, seq):
    """发送一个 MySQL 协议包，带序列号。"""
    header = struct.pack("<I", len(data) & 0xFFFFFF)[:3] + bytes([seq % 256])
    sock.sendall(header + data)


def handle_client(conn, addr):
    seq = 0
    print(f"[fake-mysql] 客户端连接: {addr}", flush=True)
    try:
        # 1. 发送 Server Greeting (seq=0)
        greeting = build_greeting()
        send_packet(conn, greeting[4:], seq)
        seq += 1

        # 2. 读取客户端 Handshake Response
        handshake, cseq = recv_packet(conn)
        if handshake is None:
            print(f"[fake-mysql] 客户端 {addr} 未发送握手响应", flush=True)
            return
        print(f"[fake-mysql] 收到握手响应 ({len(handshake)} 字节, seq={cseq})", flush=True)

        # 解析 capability flags（handshake response 的前 4 字节）
        cap_flags = struct.unpack("<I", handshake[0:4])[0]
        print(f"[fake-mysql] 客户端 capability flags: 0x{cap_flags:08x}", flush=True)

        # 3. 发送 OK 包，完成认证 (seq=1)
        send_packet(conn, build_ok_body(), seq)
        seq += 1

        # 4. 进入查询循环
        while True:
            packet, cseq = recv_packet(conn)
            if packet is None:
                print(f"[fake-mysql] 客户端 {addr} 断开连接", flush=True)
                break
            cmd = packet[0] if packet else 0
            print(f"[fake-mysql] 收到命令 0x{cmd:02x} ({len(packet)} 字节, seq={cseq})", flush=True)

            if cmd == 0x1f:  # COM_INIT_DB
                print(f"[fake-mysql] COM_INIT_DB: {packet[1:]}", flush=True)
                send_packet(conn, build_ok_body(), seq)
                seq += 1
            elif cmd == 0x03:  # COM_QUERY
                query = packet[1:].decode("utf-8", errors="replace")
                print(f"[fake-mysql] COM_QUERY: {query[:80]}", flush=True)
                send_packet(conn, build_ok_body(), seq)
                seq += 1
            elif cmd == 0x0e:  # COM_PING
                print(f"[fake-mysql] COM_PING", flush=True)
                send_packet(conn, build_ok_body(), seq)
                seq += 1
            elif cmd == 0x1b:  # COM_QUIT
                print(f"[fake-mysql] COM_QUIT", flush=True)
                break
            else:
                print(f"[fake-mysql] 未知命令 0x{cmd:02x}", flush=True)
                send_packet(conn, build_ok_body(), seq)
                seq += 1
    except Exception as e:
        print(f"[fake-mysql] 处理客户端 {addr} 出错: {e}", flush=True)
    finally:
        conn.close()


def main():
    host = "127.0.0.1"
    port = 3306
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((host, port))
    server.listen(8)
    print(f"[fake-mysql] MySQL 伪装服务器监听 {host}:{port}", flush=True)
    print("[fake-mysql] 按 Ctrl+C 停止", flush=True)
    try:
        while True:
            conn, addr = server.accept()
            t = threading.Thread(target=handle_client, args=(conn, addr), daemon=True)
            t.start()
    except KeyboardInterrupt:
        print("\n[fake-mysql] 停止", flush=True)
    finally:
        server.close()


if __name__ == "__main__":
    main()
