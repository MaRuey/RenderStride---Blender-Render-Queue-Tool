/* Windows x64 GUI launcher. The application itself remains Python. */
#include <stddef.h>

typedef unsigned short WCHAR;
typedef unsigned int DWORD;
typedef int BOOL;
typedef void *HANDLE;
typedef struct {
    DWORD size;
    WCHAR *reserved, *desktop, *title;
    DWORD x, y, width, height, chars_x, chars_y, fill, flags;
    unsigned short show, reserved_size;
    unsigned char *reserved_bytes;
    HANDLE input, output, error;
} StartupInfo;
typedef struct {
    HANDLE process, thread;
    DWORD process_id, thread_id;
} ProcessInfo;

extern DWORD GetModuleFileNameW(HANDLE, WCHAR *, DWORD);
extern DWORD GetEnvironmentVariableW(const WCHAR *, WCHAR *, DWORD);
extern DWORD SearchPathW(const WCHAR *, const WCHAR *, const WCHAR *, DWORD, WCHAR *, WCHAR **);
extern BOOL CreateProcessW(const WCHAR *, WCHAR *, void *, void *, BOOL, DWORD,
                           void *, const WCHAR *, StartupInfo *, ProcessInfo *);
extern DWORD WaitForSingleObject(HANDLE, DWORD);
extern BOOL GetExitCodeProcess(HANDLE, DWORD *);
extern BOOL CloseHandle(HANDLE);
extern void ExitProcess(DWORD) ;
extern int MessageBoxW(HANDLE, const WCHAR *, const WCHAR *, unsigned int);

#define CAPACITY 32768
#define W(text) ((const WCHAR *)L##text)
static WCHAR script[CAPACITY], interpreter[CAPACITY], path[CAPACITY], command[CAPACITY];

static size_t length(const WCHAR *value) {
    size_t n = 0;
    while (value[n]) ++n;
    return n;
}

static void append(WCHAR **dest, const WCHAR *text) {
    while (*text) *(*dest)++ = *text++;
    **dest = 0;
}

static void fail(const WCHAR *message) {
    MessageBoxW(NULL, message, W("RenderStride"), 0x10);
    ExitProcess(1);
}

static int run_python(const WCHAR *name, BOOL use_launcher) {
    DWORD found = SearchPathW(path, name, NULL, CAPACITY, interpreter, NULL);
    if (!found || found >= CAPACITY) return 0;
    if (length(script) + length(interpreter) + 9 >= CAPACITY) {
        fail(W("The application path is too long."));
    }

    WCHAR *write = command;
    append(&write, W("\""));
    append(&write, interpreter);
    append(&write, use_launcher ? W("\" -3 \"") : W("\" \""));
    append(&write, script);
    append(&write, W("\""));

    static StartupInfo startup;
    startup.size = sizeof(startup);
    ProcessInfo process;
    if (!CreateProcessW(interpreter, command, NULL, NULL, 0, 0x08000000,
                        NULL, NULL, &startup, &process)) return 0;

    WaitForSingleObject(process.process, 0xffffffff);
    DWORD result = 1;
    GetExitCodeProcess(process.process, &result);
    CloseHandle(process.thread);
    CloseHandle(process.process);
    if (result == 0) return 1;
    if (use_launcher && result == 103) return 0;
    fail(W("RenderStride could not start. Check the launcher log in "
           "%LOCALAPPDATA%\\BlenderRenderQueuePersonal or run diagnose.bat."));
    return 0;
}

void entry(void) {
    DWORD n = GetModuleFileNameW(NULL, script, CAPACITY);
    if (!n || n >= CAPACITY) fail(W("Could not resolve the application location."));
    while (n && script[n - 1] != '\\' && script[n - 1] != '/') --n;
    if (n + 11 >= CAPACITY) fail(W("The application path is too long."));
    WCHAR *write = script + n;
    append(&write, W("launch.pyw"));

    DWORD path_length = GetEnvironmentVariableW(W("PATH"), path, CAPACITY);
    if (path_length && path_length < CAPACITY &&
        (run_python(W("pyw.exe"), 1) || run_python(W("pythonw.exe"), 0))) ExitProcess(0);
    fail(W("Install Python 3.10+ with Tcl/Tk and the Windows launcher, or add pythonw.exe to PATH."));
}


