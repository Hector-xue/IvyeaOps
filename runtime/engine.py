"""Private desktop entry, never invoke the public installer or the updater."""
from __future__ import annotations
import os
import secrets
import socket
import sys
import threading
from pathlib import Path

def process_family():
    # The job only owns this server and children created under it.
    if os.name != 'nt':
        return None
    import win32job
    import win32api
    job = win32job.CreateJobObject(None, 'IvyeaOpsBeta-' + secrets.token_hex(24))
    kind = win32job.JobObjectExtendedLimitInformation
    info = win32job.QueryInformationJobObject(job, kind)
    info['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, kind, info)
    win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())
    return job

def checked_home():
    home = Path.home().resolve(strict=True)
    if home.name != 'private-v1':
        raise SystemExit('Isolated profile required')
    if getattr(sys, 'frozen', False):
        if os.name != 'nt' or home.parent.name not in ('IvyeaOps-Beta', 'IvyeaOps-Beta-CI'):
            raise SystemExit('Private Windows profile required')
        paths = {'USERPROFILE': home, 'HOME': home, 'IVYEA_HOME': home/'.ivyea',
                 'HERMES_HOME': home/'.hermes', 'APPDATA': home/'Roaming',
                 'LOCALAPPDATA': home/'Local', 'TEMP': home/'Temp', 'TMP': home/'Temp'}
        for key, directory in paths.items():
            value = os.environ.get(key)
            if not value or Path(value).resolve(strict=True) != directory or not directory.is_dir():
                raise SystemExit('Invalid private profile directory: ' + key)
    return home


def require_engine_parent():
    """Only direct children of the sibling frozen engine can run the Agent."""
    import ctypes as ct
    from ctypes import wintypes as wt
    kernel = ct.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = (wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))
    kernel.QueryFullProcessImageNameW.restype = wt.BOOL
    kernel.CloseHandle.argtypes = (wt.HANDLE,)
    kernel.CloseHandle.restype = wt.BOOL
    proc = kernel.OpenProcess(0x1000, False, os.getppid())  # PROCESS_QUERY_LIMITED_INFORMATION
    if not proc:
        raise SystemExit('Private engine is required')
    try:
        buf = ct.create_unicode_buffer(32768)
        length = wt.DWORD(len(buf))
        if not kernel.QueryFullProcessImageNameW(proc, 0, buf, ct.byref(length)):
            raise SystemExit('Unknown parent process')
        engine = Path(sys.executable).resolve(strict=True).with_name('IvyBetaEngine.exe')
        if Path(buf.value).resolve(strict=True) != engine:
            raise SystemExit('Private engine is required')
    finally:
        kernel.CloseHandle(proc)


def cli_args(args):
    # Match the commands used by the bundled Ops driver, without a shell,
    # service-management commands, interactive CLI or blanket write approval.
    if args in (['--version'], ['chat', '--help']):
        return args
    if len(args) < 3 or args[:2] != ['chat', '-p'] or not args[2].strip():
        raise SystemExit('Unsupported private Agent command')
    allowed = {'--permission-mode': {'default', 'policy'},
               '--effort': {'low', 'medium', 'high', 'xhigh', 'max'},
               '--output-format': {'stream-json'}, '--goal': None}
    i = 3
    while i < len(args):
        option = args[i]
        if option not in allowed:
            raise SystemExit('Unsupported private Agent option')
        values = allowed.pop(option)
        i += 1
        if values is not None:
            if i == len(args) or args[i] not in values:
                raise SystemExit('Unsupported private Agent option value')
            i += 1
    if '--permission-mode' in allowed:
        return [*args, '--permission-mode', 'default']
    return args


def prepare_cli():
    import filecmp
    import shutil
    engine = Path(sys.executable).resolve(strict=True)
    cli = engine.with_name('ivyea.exe')
    if (cli.resolve(strict=True) != cli or not filecmp.cmp(engine, cli, shallow=False)):
        raise SystemExit('Invalid bundled Agent CLI')
    # Only this process and its children see the private launcher. The desktop
    # supplies a fresh PATH containing only Windows system directories.
    os.environ['NoDefaultCurrentDirectoryInExePath'] = '1'
    os.environ['PATH'] = str(engine.parent) + os.pathsep + os.environ['PATH']
    os.environ['IVYEA_OPS_IVYEA_PERMISSION_MODE'] = 'policy'
    found = shutil.which('ivyea')
    if not found or Path(found).resolve(strict=True) != cli:
        raise SystemExit('Private CLI lookup failed')
    return cli


def check_installed_cli(cli):
    # Exercise the actual Ops lookup and its scrubbed subprocess environment.
    from app.services.agent_backends import locate, ivyea_cli
    from ivyea_agent import __version__
    binary = locate.find('ivyea')
    if not binary or Path(binary).resolve(strict=True) != cli:
        raise SystemExit('Ops could not locate the bundled CLI')
    if locate.version(binary, wait=45) != __version__:
        raise SystemExit('Bundled CLI version check failed')
    help_text = ivyea_cli.chat_help(binary)
    if '--permission-mode' not in help_text or '--output-format' not in help_text:
        raise SystemExit('Bundled CLI capabilities check failed')
    print('Private CLI check passed', file=sys.stderr, flush=True)


def start():
    for stream in (sys.stdout,sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding='utf-8',errors='replace')
    frozen = getattr(sys, 'frozen', False)
    cli_mode = frozen and Path(sys.executable).name.lower() == 'ivyea.exe'
    serve = sys.argv[1:2] == ['agent-serve']
    if cli_mode or serve:
        if not frozen:
            raise SystemExit('Private engine is required')
        checked_home()
        require_engine_parent()
        if cli_mode:
            args = cli_args(sys.argv[1:])
        else:
            if (not os.environ.get('IVYEA_API_TOKEN') or len(sys.argv) != 6
                or sys.argv[2:5] != ['--host', '127.0.0.1', '--port']
                or not sys.argv[5].isdigit() or not 1024 <= int(sys.argv[5]) <= 65535):
                raise SystemExit('Private engine is required')
            args = ['serve', *sys.argv[2:]]
        from ivyea_agent.cli import main
        return main(args)
    if sys.argv[1:]!=['--private'] or not os.environ.get('IVYEA_BETA_ROOT'):
        raise SystemExit('Launch from IvyeaOps Client')
    job = process_family()
    home = checked_home()
    if home != Path(os.environ.pop('IVYEA_BETA_ROOT')).resolve(strict=True):
        raise SystemExit('Isolated profile required')
    if frozen:
        cli = prepare_cli()
    if (home/'data').is_symlink() or (home/'data').resolve().parent!=home:
        raise SystemExit('Invalid data location')
    import uvicorn
    options = uvicorn.Config('ivyeaops_asgi:app', host='127.0.0.1', port=0, access_log=False,
                             proxy_headers=False, log_level='warning')
    with options.bind_socket() as sock:
        port=sock.getsockname()[1]
        # The launcher passes a unique process credential over an anonymous pipe.
        password = sys.stdin.readline().strip()
        if len(password)!=43:
            raise SystemExit('No private launch grant')
        with socket.socket() as agent:
            agent.bind(('127.0.0.1',0))
            agent_port=agent.getsockname()[1]
        os.environ.update(IVYEA_OPS_HOST='127.0.0.1',IVYEA_OPS_PORT=str(port),
                          IVYEA_OPS_DATA_DIR=str(home/'data'),IVYEA_OPS_USER='admin',
                          ADMIN_PASSWORD=password,IVYEA_OPS_IMMUTABLE_IMAGE='1',
                          IVYEA_OPS_SECRET=secrets.token_urlsafe(36),
                          IVYEA_OPS_ALLOWED_ORIGINS=f'http://127.0.0.1:{port}',
                          IVYEA_AGENT_URL=f'http://127.0.0.1:{agent_port}',
                          IVYEA_AGENT_AUTO_START='1',IVYEA_AGENT_TOKEN=secrets.token_urlsafe(32))
        from ivyeaops_asgi import app
        if frozen and home.parent.name == 'IvyeaOps-Beta-CI':
            check_installed_cli(cli)
        options.app = app
        server = uvicorn.Server(options)
        @app.middleware('http')
        async def desktop_only(request, call_next):
            from fastapi.responses import JSONResponse
            # The bundled engine may never replace itself or change its ephemeral admin.
            path = request.url.path.lower()
            if (request.headers.get('host') != f'127.0.0.1:{port}' or
                path.startswith(('/api/setup/update','/api/setup/install-stream','/api/ivyea-agent/upgrade')) or path.startswith(('/api/auth/change-password','/api/auth/register'))):
                return JSONResponse({'detail':'请在桌面客户端的设置中管理本机空间'},status_code=403)
            return await call_next(request)
        def watch():
            sys.stdin.readline()
            server.should_exit=True
        threading.Thread(target=watch,daemon=True).start()
        print('IVYEA_PORT='+str(port),flush=True)
        server.run(sockets=[sock])
        return 0 if server.started else 2

if __name__=='__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    raise SystemExit(start())
