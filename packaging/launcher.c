/* Запуск «Умного дурака» с флешки/из папки: без установки, без Python у юзера.
 *
 * Ищет рядом с собой python\python.exe и app\main.py, запускает игру
 * в этом же окне консоли и ждёт завершения. Коды возврата:
 *   0 — игра закрыта штатно, 1 — не нашёл файлы, 2 — не удалось запустить.
 */
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

static void pause_console(void) {
    wprintf(L"\nНажмите Enter, чтобы закрыть окно…");
    fflush(stdout);
    int ch;
    while ((ch = getchar()) != '\n' && ch != EOF) {
    }
}

static void fail(const wchar_t *what) {
    fwprintf(stderr, L"\nОшибка: %ls\n", what);
    wprintf(L"Проверьте, что папка игры распакована полностью:\n");
    wprintf(L"рядом с UmnyDurak.exe должны лежать папки app и python.\n");
    pause_console();
}

int wmain(void) {
    SetConsoleOutputCP(CP_UTF8);
    SetConsoleCP(CP_UTF8);

    wchar_t self[MAX_PATH];
    DWORD len = GetModuleFileNameW(NULL, self, MAX_PATH);
    if (len == 0 || len >= MAX_PATH) {
        fail(L"не удалось определить папку программы");
        return 2;
    }
    for (DWORD i = len; i > 0; --i) {
        if (self[i - 1] == L'\\' || self[i - 1] == L'/') {
            self[i - 1] = L'\0';
            break;
        }
    }

    wchar_t python[MAX_PATH * 2];
    wchar_t script[MAX_PATH * 2];
    _snwprintf(python, MAX_PATH * 2, L"%ls\\python\\python.exe", self);
    _snwprintf(script, MAX_PATH * 2, L"%ls\\app\\main.py", self);

    if (GetFileAttributesW(python) == INVALID_FILE_ATTRIBUTES || GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        fail(L"не найдены файлы игры (python\\python.exe или app\\main.py)");
        return 1;
    }

    wchar_t cmdline[MAX_PATH * 6];
    _snwprintf(cmdline, MAX_PATH * 6, L"\"%ls\" \"%ls\"", python, script);

    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    si.cb = sizeof(si);
    ZeroMemory(&pi, sizeof(pi));

    if (!CreateProcessW(python, cmdline, NULL, NULL, TRUE, 0, NULL, self, &si, &pi)) {
        wchar_t msg[256];
        _snwprintf(msg, 256, L"не удалось запустить python (код %lu)", GetLastError());
        fail(msg);
        return 2;
    }

    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 0;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);

    if (code != 0) {
        wchar_t msg[128];
        _snwprintf(msg, 128, L"игра завершилась с ошибкой (код %lu)", code);
        fail(msg);
        return (int)code;
    }
    return 0;
}
