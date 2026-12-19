"""Generate Nginx regional signaling pools from an operator-controlled CIDR map."""
import argparse
from ipaddress import ip_address, ip_network
import json
from pathlib import Path
import re


def render(config):
    pools=config['pools']
    if not isinstance(pools,dict) or not 1<=len(pools)<=64 or config['default'] not in pools:
        raise ValueError('Choose a default region and up to 64 pools.')
    upstreams=[]
    for name,servers in pools.items():
        if not re.fullmatch('[a-z][a-z0-9_]{0,39}',name) or not isinstance(servers,list) or not 1<=len(servers)<=128:
            raise ValueError('Invalid region or server list.')
        block=['upstream meeting_'+name+' {','    least_conn;']
        for address in servers:
            host,port=address.rsplit(':',1)
            ip=ip_address(host.strip('[]'))
            if not port.isdecimal() or not 0<int(port)<65536 or ip.is_unspecified or ip.is_multicast or ip.is_global or '%' in host:
                raise ValueError('Use private, numeric signaling addresses and valid ports.')
            target=f'[{ip}]' if ip.version==6 else str(ip)
            block.append(f'    server {target}:{int(port)} max_fails=2 fail_timeout=10s;')
        upstreams.extend(block+['    keepalive 32;','}'])
    geo=['geo $meeting_pool {','    default meeting_'+config['default']+';']
    seen=set()
    for prefix,name in config['routes'].items():
        network=ip_network(prefix)
        if network in seen or name not in pools or '%' in prefix:
            raise ValueError('Duplicate route or unknown pool.')
        seen.add(network)
        geo.append(f'    {network} meeting_{name};')
    template=Path(__file__).with_name('meet-proxy.conf.template').read_text()
    start=template.index('upstream highhx_meeting {')
    end=template.index('server {',start)
    return (template[:start]+'\n'.join(geo+['}']+upstreams)+'\n'+template[end:]).replace(
        'proxy_pass http://highhx_meeting;', 'proxy_pass http://$meeting_pool;')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('configuration',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    with args.configuration.open() as source:
        cfg=json.load(source)
    output=render(cfg)
    with args.output.open('x') as stream:
        stream.write(output)
