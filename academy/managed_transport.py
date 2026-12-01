"""Public-only, pinned HTTPS transport for browser-configured provider URLs."""
import http.client
import ipaddress
import json
import re
import socket
import ssl
import urllib.error
from urllib.parse import urlsplit, urlunsplit

from .management import Problem

HOST=re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
PATH=re.compile(r"/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]*\Z")


def base_url(value):
    if not isinstance(value,str) or len(value)>512 or any(ord(ch)<=32 or ord(ch)>126 for ch in value):
        raise Problem("Введите публичный HTTPS Base URL.")
    try:
        parts=urlsplit(value)
        host=parts.hostname
        port=parts.port
    except ValueError as exc:
        raise Problem("Некорректный адрес API.") from exc
    path=parts.path.rstrip("/")
    private_suffix=(".localhost",".local",".internal",".test",".invalid",".onion")
    if (parts.scheme!="https" or not host or not HOST.fullmatch(host) or host.endswith(private_suffix)
            or port not in (443,None) or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment or (path and not PATH.fullmatch(path))
            or path.endswith(("/chat/completions","/models","/v1/v1"))):
        raise Problem("Введите публичный HTTPS Base URL, например https://provider.example/v1.")
    return urlunsplit(("https",host,path,"",""))


def public_addresses(host):
    addresses=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM,proto=socket.IPPROTO_TCP)
    if not addresses:
        raise OSError("no address")
    for _,_,_,_,address in addresses:
        ip=ipaddress.ip_address(address[0])
        if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local
                or getattr(ip,"ipv4_mapped",None) or getattr(ip,"scope_id",None)
                or getattr(ip,"sixtofour",None) or getattr(ip,"teredo",None)
                or ip.version==6 and ip not in ipaddress.ip_network("2000::/3")):
            raise OSError("blocked network destination")
    return addresses


class PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        # Resolve once, reject the complete result on any private answer, and dial
        # only a literal socket address returned by the validated lookup.
        family,kind,protocol,_,address=public_addresses(self.host)[0]
        sock=socket.socket(family,kind,protocol)
        try:
            sock.settimeout(self.timeout)
            sock.connect(address)
            self.sock=self._context.wrap_socket(sock,server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def contains_key(value,key):
    if isinstance(value,str):
        return key in value
    if isinstance(value,dict):
        return any(contains_key(k,key) or contains_key(v,key) for k,v in value.items())
    if isinstance(value,list):
        return any(contains_key(v,key) for v in value)
    return False


def exchange(url,route,method,key,body,timeout,limit):
    parts=urlsplit(base_url(url))
    if route not in ("/models","/chat/completions"):
        raise ValueError("unapproved API path")
    headers={"Authorization":"Bearer "+key,"Accept":"application/json","Accept-Encoding":"identity"}
    if body is not None:
        headers["Content-Type"]="application/json"
    connection=PinnedHTTPS(parts.hostname,timeout=timeout,context=ssl.create_default_context())
    try:
        connection.request(method,parts.path+route,body=body,headers=headers)
        response=connection.getresponse()
        if response.status!=200:
            # Error bodies can echo requests or secrets. Retain safe metadata only.
            raise urllib.error.HTTPError(url,response.status,"Provider HTTP error",response.headers,None)
        blob=response.read(limit+1)
        if len(blob)>limit:
            raise ValueError("response exceeds limit")
        try:
            packet=json.loads(blob)
            if contains_key(packet,key):
                raise ValueError("credential echo")
            return packet
        except (ValueError,UnicodeError) as exc:
            raise ValueError("invalid provider JSON") from exc
    finally:
        connection.close()
