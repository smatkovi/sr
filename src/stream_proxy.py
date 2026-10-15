#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
HTTP-Proxy für Sveriges Radio MP3 Livestreams.
Verwendet wunderw wget für SSL und streamt als HTTP weiter.
"""

import sys
import os
import socket
import subprocess
import threading
import time

# Ohne browseraehnliche Kennung antwortet SRs Akamai auf jeden Abruf mit
# 403 -- auch auf den Strom. Siehe den Kommentar in sr.
USER_AGENT = ("Mozilla/5.0 (MeeGo; NokiaN9) AppleWebKit/534.13 "
              "(KHTML, like Gecko) NokiaBrowser/8.5.0 Mobile Safari/534.13")


def log(msg):
    """Log zu stderr"""
    sys.stderr.write("[PROXY] %s\n" % msg)
    sys.stderr.flush()

def stream_proxy(url, port):
    """Starte HTTP-Proxy für Livestream"""
    
    log("Starting stream proxy on port %d" % port)
    log("URL: %s" % url)
    
    # HTTP-Server Socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(('127.0.0.1', port))
    except Exception as e:
        log("Bind error: %s" % e)
        return
    
    sock.listen(5)
    log("Listening on port %d" % port)
    
    # Signal dass wir bereit sind
    print "READY:%d" % port
    sys.stdout.flush()
    
    running = [True]
    
    def handle_client(client):
        wget_proc = None
        try:
            # Request lesen
            request = client.recv(4096)
            log("Client request: %s" % request.split('\r\n')[0])
            
            # HTTP Response Header - Chunked Encoding
            header = "HTTP/1.1 200 OK\r\n"
            header += "Content-Type: audio/mpeg\r\n"
            header += "Transfer-Encoding: chunked\r\n"
            header += "Connection: keep-alive\r\n"
            header += "Cache-Control: no-cache\r\n\r\n"
            
            client.sendall(header)
            log("Header sent, starting wget...")
            
            # Starte wget mit wunderw (hat modernes SSL)
            # close_fds: sonst erbt wget den lauschenden Sockel und haelt
            # den Port fest, auch wenn der Vermittler laengst beendet ist.
            wget_proc = subprocess.Popen(
                ['/opt/wunderw/bin/wget', '--user-agent=' + USER_AGENT,
                 '-q', '-O', '-', '--timeout=30', url],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                close_fds=True
            )
            
            log("wget started, PID %d" % wget_proc.pid)
            
            bytes_sent = 0
            while running[0]:
                chunk = wget_proc.stdout.read(16384)
                if not chunk:
                    if wget_proc.poll() is not None:
                        log("wget ended with code %d" % wget_proc.returncode)
                        break
                    time.sleep(0.05)
                    continue
                
                try:
                    # Chunked encoding: size in hex, data, CRLF
                    chunk_header = "%x\r\n" % len(chunk)
                    client.sendall(chunk_header + chunk + "\r\n")
                    bytes_sent += len(chunk)
                    
                    if bytes_sent % (256*1024) < 16384:
                        log("Streamed %d KB" % (bytes_sent / 1024))
                except Exception as e:
                    log("Send error: %s" % e)
                    break
            
            # Final chunk
            try:
                client.sendall("0\r\n\r\n")
            except:
                pass
            
            log("Client disconnected, sent %d bytes" % bytes_sent)
            
        except Exception as e:
            log("Client error: %s" % e)
        finally:
            if wget_proc:
                try:
                    wget_proc.terminate()
                except:
                    pass
            try:
                client.close()
            except:
                pass
    
    # Accept-Loop
    sock.settimeout(1.0)
    log("Ready for connections")
    
    while running[0]:
        try:
            client, addr = sock.accept()
            log("New client from %s" % str(addr))
            t = threading.Thread(target=handle_client, args=(client,))
            t.daemon = True
            t.start()
        except socket.timeout:
            pass
        except Exception as e:
            log("Accept error: %s" % e)
            break
    
    log("Proxy shutting down")
    sock.close()

if __name__ == '__main__':
    if len(sys.argv) < 3:
        print "Usage: stream_proxy.py <url> <port>"
        sys.exit(1)
    
    url = sys.argv[1]
    port = int(sys.argv[2])
    stream_proxy(url, port)
