/* st_inject <pid> <путь к библиотеке> — подгрузить библиотеку в процесс игры (той же разрядности).
   Код выхода: 0 — подгрузилась, 2 — нет доступа к процессу, 3..6 — другие ошибки. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdlib.h>
#include <wchar.h>

int wmain(int argc, wchar_t **argv)
{
    DWORD pid, code = 0;
    HANDLE proc, th;
    SIZE_T len;
    void *mem;
    FARPROC load;
    if (argc < 3)
        return 1;
    pid = (DWORD)wcstoul(argv[1], NULL, 10);
    proc = OpenProcess(PROCESS_CREATE_THREAD | PROCESS_QUERY_INFORMATION | PROCESS_VM_OPERATION |
                           PROCESS_VM_WRITE | PROCESS_VM_READ, FALSE, pid);
    if (!proc)
        return 2;
    len = (wcslen(argv[2]) + 1) * sizeof(wchar_t);
    mem = VirtualAllocEx(proc, NULL, len, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (!mem || !WriteProcessMemory(proc, mem, argv[2], len, NULL))
        return 3;
    load = GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "LoadLibraryW");
    th = CreateRemoteThread(proc, NULL, 0, (LPTHREAD_START_ROUTINE)load, mem, 0, NULL);
    if (!th)
        return 4;
    if (WaitForSingleObject(th, 10000) != WAIT_OBJECT_0)
        return 5;
    GetExitCodeThread(th, &code);
    VirtualFreeEx(proc, mem, 0, MEM_RELEASE);
    CloseHandle(th);
    CloseHandle(proc);
    return code ? 0 : 6;
}
