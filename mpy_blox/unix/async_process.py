# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

from micropython import const

import asyncio
import ffi
import select
import struct
import uctypes
from logging import getLogger
from asyncio import sleep, sleep_ms

# Open libc
libc = ffi.open("libc.so.6")

# Load FFI C functions
# int posix_spawnp(pid_t *restrict pid, const char *restrict path, const posix_spawn_file_actions_t *restrict file_actions, const posix_spawnattr_t *restrict attrp, char *const argv[restrict], char *const envp[restrict]);
posix_spawnp = libc.func('i', 'posix_spawnp', 'pppppp')
# int posix_spawn_file_actions_init(posix_spawn_file_actions_t *file_actions);
posix_spawn_file_actions_init = libc.func('i', 'posix_spawn_file_actions_init', 'p')
# int posix_spawn_file_actions_destroy(posix_spawn_file_actions_t *file_actions);
posix_spawn_file_actions_destroy = libc.func('i', 'posix_spawn_file_actions_destroy', 'p')
# int posix_spawn_file_actions_adddup2(posix_spawn_file_actions_t *file_actions, int fildes, int newfildes);
posix_spawn_file_actions_adddup2 = libc.func('i', 'posix_spawn_file_actions_adddup2', 'pii')
# int posix_spawn_file_actions_addclose(posix_spawn_file_actions_t *file_actions, int fildes);
posix_spawn_file_actions_addclose = libc.func('i', 'posix_spawn_file_actions_addclose', 'pi')
# int kill(pid_t pid, int sig)
kill = libc.func('i', 'kill', 'ii')
# int pipe(int fildes[2]);
pipe = libc.func('i', 'pipe', 'p')
# int close(int fildes);
close = libc.func('i', 'close', 'i')
# pid_t waitpid(pid_t pid, int *stat_loc, int options);
waitpid = libc.func('i', 'waitpid', 'ipi')
# ssize_t read(int fd, void buf[.count], size_t count)
read = libc.func('i', 'read', 'ipi')


# Signals
SIGTERM = const(15)
SIGKILL = const(9)

# Flags
WNOHANG = const(1)


logger = getLogger('async_process')


def _build_argv(program: str, *args: str) -> tuple[bytearray, list[bytes]]:
    """Builds char** argv array for FFI.

       Beware: keep both return values alive!
    """
    # Encode all arguments as null-terminated C strings
    args_array = [program.encode('utf-8') + b'\0']
    args_array.extend(arg.encode('utf-8') + b'\0' for arg in args)

    # Create array of pointers (NULL-terminated)
    ptr_size = struct.calcsize('P')
    argv = bytearray((len(args_array) + 1) * ptr_size)
    for i, s in enumerate(args_array):
        ptr = uctypes.addressof(s)
        struct.pack_into('P', argv, i * ptr_size, ptr)

    return argv, args_array


class AsyncFDStream:
    mode_mask = 0
    def __init__(self, fd: int, check_ms = 10):
        self.fd = fd
        self.check_ms = check_ms

        self.poller = poller = select.poll()
        poller.register(self.fd, self.mode_mask)

    async def wait(self):
        poll = self.poller.poll
        check_ms = self.check_ms
        while not poll(0):
            await sleep_ms(check_ms)


class AsyncFDStreamReader(AsyncFDStream):
    mode_mask = select.POLLIN

    async def read(self, size=8192):
        await self.wait()
        buf = bytearray(size)
        n = read(self.fd, buf, size)

        if n <= 0:
            return b''

        return bytes(buf[:n])

    def close(self):
        close(self.fd)


class AsyncProcess:
    def __init__(self, program: str, *args: str,
                 stdout: bool = True, stderr: bool = False) -> None:
        self.exit_code: int | None = None
        self._wait_task = None
        self._kill_task = None

        file_actions: bytearray | None = None
        try:
            # Create pipes for communication if needed
            pipe_fds = bytearray(8) # int[2]
            file_actions = bytearray(80)  # posix_spawn_file_actions_t
            posix_spawn_file_actions_init(file_actions)

            # stdout
            stdout_write_pipe = None
            if stdout:
                if pipe(pipe_fds) == -1:
                    raise OSError("pipe failed (stdout)")
                stdout_read_pipe, stdout_write_pipe = struct.unpack('ii', pipe_fds)
                posix_spawn_file_actions_adddup2(file_actions, stdout_write_pipe, 1)
                posix_spawn_file_actions_addclose(file_actions, stdout_read_pipe)
                posix_spawn_file_actions_addclose(file_actions, stdout_write_pipe)
                self.stdout = AsyncFDStreamReader(stdout_read_pipe)
            else:
                posix_spawn_file_actions_addclose(file_actions, 1)
                self.stdout = None

            # stderr
            stderr_write_pipe = None
            if stderr:
                if pipe(pipe_fds) == -1:
                    raise OSError("pipe failed (stderr)")
                stderr_read_pipe, stderr_write_pipe = struct.unpack('ii', pipe_fds)
                posix_spawn_file_actions_adddup2(file_actions, stderr_write_pipe, 2)
                posix_spawn_file_actions_addclose(file_actions, stderr_read_pipe)
                posix_spawn_file_actions_addclose(file_actions, stderr_write_pipe)
                self.stderr = AsyncFDStreamReader(stderr_read_pipe)
            else:
                posix_spawn_file_actions_addclose(file_actions, 2)
                self.stderr = None

            # Spawn process
            self.argv, self.args = _build_argv(program, *args)
            pid_buf = bytearray(4)
            result = posix_spawnp(
                pid_buf,  # pid output
                self.args[0],  # path to executable
                file_actions,  # file actions
                0,  # spawn attributes (NULL)
                self.argv,  # argv array
                0  # envp (NULL = inherit)
            )
            if result != 0:
                raise OSError(f"posix_spawn failed: {result}")

            self.pid = struct.unpack('i', pid_buf)[0]
        finally:
            if file_actions:
                posix_spawn_file_actions_destroy(file_actions)

        # Only keep read ends of stdout/stderr
        if stdout_write_pipe is not None:
            close(stdout_write_pipe)
        if stderr_write_pipe is not None:
            close(stderr_write_pipe)

        logger.info("Process opened: %s", self.pid)

        # Background reaper: tracks liveness without anyone reading pipes
        self._wait_task = asyncio.create_task(self._reap_loop())

    @property
    def running(self) -> bool:
        return self.exit_code is None

    async def _reap_loop(self):
        pid = self.pid
        status = bytearray(4)
        while waitpid(pid, status, WNOHANG) != pid:
            await sleep_ms(50)

        # Parse the child exit status
        i_status: int = struct.unpack('i', status)[0]
        if i_status & 0x7F == 0:
            # Normal exit, without signal
            self.exit_code = (i_status >> 8) & 0xFF
        else:
            # Signal termination.
            # A negative exit_code value -N indicates termination by signal N.
            self.exit_code = -(i_status & 0x7F)

        if self._kill_task is not None:
            self._kill_task.cancel()
            self._kill_task = None

    async def close(self) -> int:
        if self.exit_code is not None:
            return self.exit_code

        # Close our pipes to stop communication
        if self.stdout:
            self.stdout.close()
        if self.stderr:
            self.stderr.close()

        # Signal termination
        pid = self.pid
        logger.info("Sending SIGTERM to %s", pid)
        kill(pid, SIGTERM)

        # Prepare to kill the child if it's stuck
        if self._kill_task is None:
            async def kill_after_10s():
                await sleep(10)
                logger.warning("Escalating to SIGKILL for child pid %s", pid)
                kill(pid, SIGKILL)

            self._kill_task = asyncio.create_task(kill_after_10s())

        # Wait for the reaper to observe the exit (single reaper, so
        # concurrent close() calls are safe and idempotent)
        await self._wait_task

        return self.exit_code

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, tb):
        if self.exit_code is None:
            await self.close()
