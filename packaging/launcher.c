/* Sky.exe: starts the Python that lives in runtime\ next to it and hands it the app.

   It exists so that Windows calls the program "Sky" in Task Manager and beside the microphone icon, and so
   that a Python installed on the PC, or a stray setting for one, never gets a say. runtime\python312._pth does the
   rest of that: it lists the only folders Python may load code from. */

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <stdlib.h>
#include <wchar.h>

#ifndef LONGEST                 /* longest path inside the program folder; build.py fills in the real number */
#define LONGEST 120
#endif
#define ROOM 32768              /* the longest path Windows can have */

typedef int (*PyMain)(int, wchar_t **);

static wchar_t here[ROOM];      /* the program folder, without a backslash at the end */

/* What Python runs. The same as "-m sky", plus a net: without a console, a crash would otherwise just look
   like nothing happening. */
static const wchar_t BOOT[] =
    L"import runpy\n"
    L"try:\n"
    L"    runpy._run_module_as_main('sky')\n"
    L"except Exception as problem:\n"
    L"    import ctypes, os, sys, traceback\n"
    L"    try:\n"
    L"        os.makedirs(os.environ['SKY_HOME'], exist_ok=True)\n"
    L"        with open(os.path.join(os.environ['SKY_HOME'], 'crash.txt'), 'w', encoding='utf-8') as file:\n"
    L"            traceback.print_exc(file=file)\n"
    L"    except OSError:\n"
    L"        pass\n"
    L"    if '--check' not in sys.argv:\n"
    L"        ctypes.windll.user32.MessageBoxW(None, 'Sky fell over.\\n\\n%s: %s\\n\\n'\n"
    L"            'The details are in crash.txt, in the data folder. If this keeps happening, unzip a fresh copy: '\n"
    L"            'antivirus programs sometimes remove parts of programs they have never seen before.'\n"
    L"            % (type(problem).__name__, str(problem)[:300]), 'Sky', 0x10030)\n"
    L"    sys.exit(1)\n";

static int sorry(const wchar_t *text)
{
    MessageBoxW(NULL, text, L"Sky", MB_OK | MB_ICONWARNING | MB_SETFOREGROUND);
    return 1;
}

static wchar_t *join(const wchar_t *folder, const wchar_t *name)
{
    size_t room = wcslen(folder) + wcslen(name) + 2;
    wchar_t *path = malloc(room * sizeof *path);
    if (!path)
        ExitProcess(1);
    wcscpy(path, folder);
    wcscat(path, L"\\");
    return wcscat(path, name);
}

static BOOL exists(const wchar_t *name)
{
    wchar_t *path = join(here, name);
    BOOL found = GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
    free(path);
    return found;
}

/* Changes the environment for the C library that Python and Qt share as well: it keeps a copy from before we started. */
static void set(const wchar_t *name, const wchar_t *value)
{
    typedef int (*Put)(const wchar_t *, const wchar_t *);
    HMODULE library = LoadLibraryExW(L"ucrtbase.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    Put put = library ? (Put)(void *)GetProcAddress(library, "_wputenv_s") : NULL;
    SetEnvironmentVariableW(name, value);
    if (put)
        put(name, value ? value : L"");
}

/* Makes the folder if need be and tries it out, because asking Windows about permissions gives the wrong answer. */
static BOOL can_write(const wchar_t *folder)
{
    wchar_t *path = join(folder, L"write-test.tmp");
    HANDLE file;
    CreateDirectoryW(folder, NULL);
    file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE,
                       NULL);
    free(path);
    if (file == INVALID_HANDLE_VALUE)
        return FALSE;
    CloseHandle(file);
    return TRUE;
}

/* Settings live in data\ in the program folder, unless that was unzipped somewhere read-only like Program Files. */
static void choose_home(void)
{
    static wchar_t local[ROOM];
    wchar_t *data;
    DWORD length;
    if (GetEnvironmentVariableW(L"SKY_HOME", NULL, 0) > 1)
        return;
    data = join(here, L"data");
    if (!can_write(data)) {
        length = ExpandEnvironmentStringsW(L"%LOCALAPPDATA%\\Sky", local, ROOM);
        if (length && length <= ROOM && local[0] != L'%' && can_write(local))
            data = local;
    }
    set(L"SKY_HOME", data);
}

static BOOL too_deep(void)
{
    typedef BOOLEAN (WINAPI *Enabled)(void);
    Enabled enabled = (Enabled)(void *)GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "RtlAreLongPathsEnabled");
    return wcslen(here) + 1 + LONGEST >= MAX_PATH && enabled && !enabled();
}

int WINAPI wWinMain(HINSTANCE self, HINSTANCE unused, PWSTR line, int show)
{
    /* Settings other programs leave behind that would send Qt looking for its parts in the wrong place. */
    static const wchar_t *const strays[] = {L"QT_PLUGIN_PATH", L"QT_QPA_PLATFORM_PLUGIN_PATH", L"QT_QPA_PLATFORM",
                                            L"QT_QPA_PLATFORMTHEME", L"QT_STYLE_OVERRIDE"};
    static wchar_t exe[ROOM];
    wchar_t **given, **args, *slash, *library;
    int count = 0, used = 0, i;
    HMODULE python;
    PyMain run;
    (void)self; (void)unused; (void)line; (void)show;

    i = (int)GetModuleFileNameW(NULL, exe, ROOM);
    if (i <= 0 || i >= ROOM)
        return sorry(L"Windows won't say where Sky is. Move its folder somewhere simple, like C:\\Sky.");
    wcscpy(here, exe);
    slash = wcsrchr(here, L'\\');
    if (slash)
        *slash = 0;

    if (!exists(L"runtime\\python312.dll") || !exists(L"runtime\\python312.zip") || !exists(L"runtime\\packages")
        || !exists(L"app\\sky\\__init__.py"))
        return sorry(L"Sky can't find the rest of itself.\n\n"
                     L"If you opened it from inside the zip: right-click the zip, choose \"Extract All\", and start "
                     L"Sky from the new folder.\n\n"
                     L"If you did unzip it, something removed a part. Antivirus programs do that to programs they have "
                     L"never seen before. Unzip a fresh copy.");
    if (too_deep())
        return sorry(L"This folder is too many folders deep for Windows.\n\n"
                     L"Move the Sky folder somewhere shorter, like C:\\Sky, and start it from there.");

    choose_home();
    for (i = 0; i < (int)(sizeof strays / sizeof *strays); i++)
        set(strays[i], NULL);
    if (!GetEnvironmentVariableW(L"OPENBLAS_NUM_THREADS", NULL, 0))
        set(L"OPENBLAS_NUM_THREADS", L"1");     /* or numpy starts a thread per core to do nothing */
    SetCurrentDirectoryW(here);     /* don't keep someone's folder or USB stick busy for as long as we run */

    /* DLLs come from our own folders and from Windows, never from the current folder or PATH. */
    SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
    library = join(here, L"runtime");
    AddDllDirectory(library);
    library = join(library, L"python312.dll");
    python = LoadLibraryExW(library, NULL, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
    run = python ? (PyMain)(void *)GetProcAddress(python, "Py_Main") : NULL;
    if (!run)
        return sorry(L"Windows wouldn't load a part of Sky (runtime\\python312.dll).\n\n"
                     L"It may be damaged, or an antivirus program may be holding it. Unzip a fresh copy.");

    given = CommandLineToArgvW(GetCommandLineW(), &count);
    args = calloc((size_t)count + 7, sizeof *args);
    if (!given || !args)
        return 1;
    args[used++] = exe;
    args[used++] = L"-I";           /* ignore every PYTHON* setting, even the ones read before python312._pth */
    args[used++] = L"-X";
    args[used++] = L"utf8";
    args[used++] = L"-c";
    args[used++] = (wchar_t *)BOOT;
    for (i = 1; i < count; i++)
        args[used++] = given[i];
    return run(used, args);
}
