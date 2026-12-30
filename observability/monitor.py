"""Sample Docker cgroups and account for this monitor's own CPU and peak RSS."""
import argparse
import http.client
import json
import platform
import resource
import signal
import socket
import subprocess
import time
from pathlib import Path


class DockerConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__('localhost', timeout=10)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def socket_path():
    value = subprocess.check_output(
        ['docker', 'context', 'inspect', '--format', '{{json .Endpoints.docker.Host}}'], text=True)
    host = json.loads(value)
    if not host.startswith('unix://'):
        raise RuntimeError('Resource measurements require a local Unix Docker socket')
    return host[7:]


def stats(path, container):
    connection = DockerConnection(path)
    try:
        connection.request('GET', f'/containers/{container}/stats?stream=false&one-shot=true')
        response = connection.getresponse()
        data = json.loads(response.read())
        if response.status != 200:
            raise RuntimeError(f'Docker stats HTTP {response.status}')
        return data
    finally:
        connection.close()


def memory_bytes(data):
    memory = data['memory_stats']
    cache = memory.get('stats', {}).get('inactive_file',
                memory.get('stats', {}).get('total_inactive_file', 0))
    return max(0, memory.get('usage', 0) - cache)


def own_resources():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return dict(cpu_seconds=usage.ru_utime + usage.ru_stime,
                peak_rss_bytes=usage.ru_maxrss * (1 if platform.system() == 'Darwin' else 1024))


def checkpoint(output, rows, errors):
    target = output.with_suffix('.checkpoint.json')
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(dict(samples=rows, errors=errors)) + '\n')
    temporary.replace(target)


def wait_for_samples(process, output, boundary, components, timeout=30):
    """Wait for actual samples after the boundary while all cgroups are alive."""
    deadline = time.monotonic() + timeout
    target = output.with_suffix('.checkpoint.json')
    missing = set(components)
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError('Resource monitor exited before the final samples')
        if target.exists():
            state = json.loads(target.read_text())
            if state['errors']:
                raise RuntimeError('Resource monitor failed: ' + '; '.join(state['errors']))
            missing = {name for name in components
                       if state['samples'].get(name, {}).get('time', 0) <= boundary}
            if not missing:
                return
        time.sleep(0.1)
    raise RuntimeError('Final resource sample timeout: ' + ', '.join(sorted(missing)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    names = json.loads(args.config.read_text())
    path = socket_path()
    running = True
    def stop(signum, frame):
        nonlocal running
        running = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    previous, errors = {}, []
    started = time.time()
    with args.output.open('w') as stream:
        while running:
            tick = time.monotonic()
            for component, container in names.items():
                try:
                    data = stats(path, container)
                    row = dict(time=time.time(), component=component,
                               cpu_seconds=data['cpu_stats']['cpu_usage']['total_usage'] / 1e9,
                               ram_bytes=memory_bytes(data))
                    if component in previous:
                        before = previous[component]
                        row['cpu_percent'] = max(0, row['cpu_seconds'] - before['cpu_seconds']) / (row['time'] - before['time']) * 100
                    previous[component] = row
                    stream.write(json.dumps(row) + '\n')
                except Exception as failure:
                    errors.append(f'{component}: {failure}')
            previous['monitor'] = dict(time=time.time(), component='monitor', **own_resources())
            stream.write(json.dumps(previous['monitor']) + '\n')
            stream.flush()
            checkpoint(args.output, previous, errors)
            if not args.output.with_suffix('.ready').exists():
                args.output.with_suffix('.ready').touch()
            while running and time.monotonic() - tick < 1:
                time.sleep(0.05)
    args.output.with_suffix('.summary.json').write_text(json.dumps(dict(
        start=started, end=time.time(), errors=errors, **own_resources()), indent=2) + '\n')
    if errors:
        raise SystemExit('Resource monitor failed; inspect its summary')


if __name__ == '__main__':
    main()
