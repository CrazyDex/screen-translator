/* Экранный переводчик: показ перевода внутри OpenGL-игры (как оверлеи Steam и Discord).
 *
 * Библиотека подгружается в процесс игры (st_inject.exe), перехватывает wglSwapBuffers / SwapBuffers
 * и перед показом каждого кадра:
 *   1) по запросу копирует кадр игры в общую память — программа распознаёт текст (работает и в
 *      полноэкранном режиме, где снимок экрана средствами Windows бывает чёрным);
 *   2) рисует поверх кадра готовую картинку перевода из общей памяти.
 * Рисует в своём OpenGL-контексте на том же окне, поэтому состояние игры не трогает.
 * Если программа-переводчик закрылась (нет «пульса» 3 с), перевод не рисуется.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <GL/gl.h>
#include <stdio.h>
#include "shared.h"

#ifndef GL_BGRA_EXT
#define GL_BGRA_EXT 0x80E1
#endif
#ifndef GL_UNPACK_ROW_LENGTH
#define GL_UNPACK_ROW_LENGTH 0x0CF2
#endif

typedef BOOL(WINAPI *SwapFn)(HDC);

static StShared *sh;
static BYTE *ov_buf, *cap_buf;
static HGLRC my_ctx;
static HDC my_dc;
static GLuint tex;
static LONG tex_seq = -1;
static int tex_pw, tex_ph, tex_w, tex_h; /* размер текстуры (степень двойки — для старого OpenGL) и картинки */
static SwapFn orig_wgl, orig_gdi;
static DWORD tls_busy = TLS_OUT_OF_INDEXES;

static void on_frame(HDC hdc)
{
    HWND wnd;
    RECT rc;
    POINT pt = {0, 0};
    int w, h;
    HGLRC game_ctx;
    HDC game_dc;
    LONG req, ov;
    BOOL show;

    if (!sh)
        return;
    wnd = WindowFromDC(hdc);
    if (!wnd || !GetClientRect(wnd, &rc))
        return;
    w = rc.right - rc.left;
    h = rc.bottom - rc.top;
    if (w <= 0 || h <= 0 || w > ST_MAXW || h > ST_MAXH)
        return;
    ClientToScreen(wnd, &pt);
    sh->client_x = pt.x;
    sh->client_y = pt.y;
    sh->game_w = w;
    sh->game_h = h;
    InterlockedIncrement(&sh->frames);

    req = sh->cap_req;
    ov = sh->ov_seq;
    show = sh->ov_on && (LONG)(GetTickCount() - (DWORD)sh->app_beat) < 3000;
    if (req == sh->cap_done && ov == tex_seq && !(show && tex))
        return; /* ничего делать не нужно — не переключаем контексты */

    game_ctx = wglGetCurrentContext();
    game_dc = wglGetCurrentDC();
    if (!my_ctx || my_dc != hdc) {
        if (my_ctx) {
            wglMakeCurrent(NULL, NULL);
            wglDeleteContext(my_ctx);
        }
        my_ctx = wglCreateContext(hdc);
        my_dc = hdc;
        tex = 0;
        tex_seq = -1;
        tex_pw = tex_ph = 0;
        if (!my_ctx) {
            sh->error = (LONG)GetLastError();
            if (game_ctx)
                wglMakeCurrent(game_dc ? game_dc : hdc, game_ctx);
            return;
        }
        sh->gl_ok = 1;
    }
    if (!wglMakeCurrent(hdc, my_ctx)) {
        sh->error = (LONG)GetLastError();
        if (game_ctx)
            wglMakeCurrent(game_dc ? game_dc : hdc, game_ctx);
        return;
    }

    if (req != sh->cap_done) {
        glReadBuffer(GL_BACK);
        glPixelStorei(GL_PACK_ALIGNMENT, 4);
        glReadPixels(0, 0, w, h, GL_BGRA_EXT, GL_UNSIGNED_BYTE, cap_buf);
        sh->cap_w = w;
        sh->cap_h = h;
        MemoryBarrier();
        sh->cap_done = req;
    }

    if (ov != tex_seq) {
        int ow = sh->ov_w, oh = sh->ov_h;
        MemoryBarrier();
        if (ow > 0 && oh > 0 && ow <= ST_MAXW && oh <= ST_MAXH) {
            int pw = 1, ph = 1;
            GLenum err;
            while (pw < ow)
                pw <<= 1;
            while (ph < oh)
                ph <<= 1;
            if (!tex)
                glGenTextures(1, &tex);
            glBindTexture(GL_TEXTURE_2D, tex);
            if (pw != tex_pw || ph != tex_ph) { /* текстура 2^n×2^m, картинка — в её левом верхнем углу */
                glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
                glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
                glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP);
                glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP);
                glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, pw, ph, 0, GL_BGRA_EXT, GL_UNSIGNED_BYTE, NULL);
                tex_pw = pw;
                tex_ph = ph;
            }
            glPixelStorei(GL_UNPACK_ALIGNMENT, 4);
            glPixelStorei(GL_UNPACK_ROW_LENGTH, 0);
            glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, ow, oh, GL_BGRA_EXT, GL_UNSIGNED_BYTE, ov_buf);
            tex_w = ow;
            tex_h = oh;
            err = glGetError();
            if (err)
                sh->error = 0x10000 + (LONG)err;
        }
        tex_seq = ov;
        sh->ov_ack = ov;
    }

    if (show && tex) {
        glViewport(0, 0, w, h);
        glMatrixMode(GL_PROJECTION);
        glLoadIdentity();
        glOrtho(0, 1, 1, 0, -1, 1); /* (0,0) — левый верхний угол */
        glMatrixMode(GL_MODELVIEW);
        glLoadIdentity();
        glDisable(GL_DEPTH_TEST);
        glDisable(GL_CULL_FACE);
        glDisable(GL_SCISSOR_TEST);
        glDisable(GL_LIGHTING);
        glDrawBuffer(GL_BACK);
        glEnable(GL_TEXTURE_2D);
        glBindTexture(GL_TEXTURE_2D, tex);
        glEnable(GL_BLEND);
        glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA); /* картинка уже с premultiplied alpha */
        glColor4f(1, 1, 1, 1);
        glBegin(GL_QUADS);
        {
            float u = (float)tex_w / tex_pw, v = (float)tex_h / tex_ph;
            float x = (float)tex_w / w, y = (float)tex_h / h; /* картинка в пикселях игры, от левого верхнего угла */
            glTexCoord2f(0, 0); glVertex2f(0, 0);
            glTexCoord2f(u, 0); glVertex2f(x, 0);
            glTexCoord2f(u, v); glVertex2f(x, y);
            glTexCoord2f(0, v); glVertex2f(0, y);
        }
        glEnd();
        glDisable(GL_BLEND);
        glDisable(GL_TEXTURE_2D);
    }

    wglMakeCurrent(game_dc ? game_dc : hdc, game_ctx);
}

static BOOL guarded(SwapFn orig, HDC hdc)
{
    BOOL r;
    if (tls_busy == TLS_OUT_OF_INDEXES || TlsGetValue(tls_busy))
        return orig(hdc); /* SwapBuffers внутри вызывает wglSwapBuffers — рисуем один раз */
    TlsSetValue(tls_busy, (LPVOID)1);
#ifdef _MSC_VER
    __try {
        on_frame(hdc);
    } __except (EXCEPTION_EXECUTE_HANDLER) { /* сбой в переводе не должен ронять игру */
        if (sh)
            sh->error = -1;
    }
#else
    on_frame(hdc);
#endif
    r = orig(hdc);
    TlsSetValue(tls_busy, NULL);
    return r;
}

static BOOL WINAPI hook_wgl(HDC hdc) { return guarded(orig_wgl, hdc); }
static BOOL WINAPI hook_gdi(HDC hdc) { return guarded(orig_gdi, hdc); }

/* --- перехват в начале функции ---
 * x86: системные функции Windows начинаются с «mov edi, edi», а перед ними 5 байт пустоты — место
 * специально для перехвата (hotpatch): пишем туда jmp на свою функцию, а «mov edi, edi» меняем на
 * короткий прыжок назад. Если функцию уже перехватил кто-то другой (оверлей Steam, Discord) прыжком
 * E9 — встаём перед ним: вызываем его перехватчик как «оригинал». */
static void *patch_entry(BYTE *p, void *hook)
{
    DWORD old;
    if (p[0] == 0xE9) { /* jmp rel32 — чужой перехват */
        BYTE *target = p + 5 + *(LONG *)(p + 1);
        if (!VirtualProtect(p, 5, PAGE_EXECUTE_READWRITE, &old))
            return NULL;
        *(LONG *)(p + 1) = (LONG)((BYTE *)hook - (p + 5));
        VirtualProtect(p, 5, old, &old);
        FlushInstructionCache(GetCurrentProcess(), p, 5);
        return target;
    }
#ifndef _WIN64
    if (p[0] == 0xEB && p[1] == 0xF9 && p[-5] == 0xE9) { /* уже hotpatch-нут кем-то */
        BYTE *pre = p - 5;
        BYTE *target = pre + 5 + *(LONG *)(pre + 1);
        if (!VirtualProtect(pre, 5, PAGE_EXECUTE_READWRITE, &old))
            return NULL;
        *(LONG *)(pre + 1) = (LONG)((BYTE *)hook - (pre + 5));
        VirtualProtect(pre, 5, old, &old);
        FlushInstructionCache(GetCurrentProcess(), pre, 5);
        return target;
    }
    if (p[0] == 0x8B && p[1] == 0xFF) { /* mov edi, edi */
        BYTE *pre = p - 5;
        int i;
        for (i = 0; i < 5; i++)
            if (pre[i] != 0x90 && pre[i] != 0xCC)
                return NULL;
        if (!VirtualProtect(pre, 7, PAGE_EXECUTE_READWRITE, &old))
            return NULL;
        pre[0] = 0xE9;
        *(LONG *)(pre + 1) = (LONG)((BYTE *)hook - (pre + 5));
        p[0] = 0xEB;
        p[1] = 0xF9;
        VirtualProtect(pre, 7, old, &old);
        FlushInstructionCache(GetCurrentProcess(), pre, 7);
        return p + 2;
    }
#endif
    return NULL;
}

/* --- перехват через таблицу импорта всех загруженных модулей (запасной путь) --- */
static int patch_iat(HMODULE mod, const char *dll, void *real, void *hook)
{
    BYTE *base = (BYTE *)mod;
    IMAGE_DOS_HEADER *dos = (IMAGE_DOS_HEADER *)base;
    IMAGE_NT_HEADERS *nt;
    IMAGE_DATA_DIRECTORY dir;
    IMAGE_IMPORT_DESCRIPTOR *imp;
    int n = 0;
    if (dos->e_magic != IMAGE_DOS_SIGNATURE)
        return 0;
    nt = (IMAGE_NT_HEADERS *)(base + dos->e_lfanew);
    dir = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    if (!dir.VirtualAddress)
        return 0;
    for (imp = (IMAGE_IMPORT_DESCRIPTOR *)(base + dir.VirtualAddress); imp->Name; imp++) {
        IMAGE_THUNK_DATA *t;
        if (lstrcmpiA((char *)(base + imp->Name), dll) != 0)
            continue;
        for (t = (IMAGE_THUNK_DATA *)(base + imp->FirstThunk); t->u1.Function; t++) {
            if ((void *)t->u1.Function == real) {
                DWORD old;
                if (VirtualProtect(&t->u1.Function, sizeof(void *), PAGE_READWRITE, &old)) {
                    t->u1.Function = (ULONG_PTR)hook;
                    VirtualProtect(&t->u1.Function, sizeof(void *), old, &old);
                    n++;
                }
            }
        }
    }
    return n;
}

static int patch_all_iat(const char *dll, void *real, void *hook)
{
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, GetCurrentProcessId());
    MODULEENTRY32W me;
    HMODULE self = NULL;
    int n = 0;
    if (snap == INVALID_HANDLE_VALUE)
        return 0;
    GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                       (LPCWSTR)&patch_all_iat, &self);
    me.dwSize = sizeof(me);
    if (Module32FirstW(snap, &me)) {
        do {
            if (me.hModule != self)
                n += patch_iat(me.hModule, dll, real, hook);
        } while (Module32NextW(snap, &me));
    }
    CloseHandle(snap);
    return n;
}

static void install_hooks(void)
{
    HMODULE gl = GetModuleHandleA("opengl32.dll");
    HMODULE gdi = GetModuleHandleA("gdi32.dll");
    void *wgl = gl ? (void *)GetProcAddress(gl, "wglSwapBuffers") : NULL;
    void *gdis = gdi ? (void *)GetProcAddress(gdi, "SwapBuffers") : NULL;
    int mode = 0;
    if (wgl && (orig_wgl = (SwapFn)patch_entry((BYTE *)wgl, (void *)hook_wgl)))
        mode = 1;
    if (gdis && (orig_gdi = (SwapFn)patch_entry((BYTE *)gdis, (void *)hook_gdi)))
        mode = 1;
    if (!mode) { /* запасной путь: таблицы импорта */
        if (wgl) {
            orig_wgl = (SwapFn)wgl;
            if (patch_all_iat("opengl32.dll", wgl, (void *)hook_wgl))
                mode = 2;
        }
        if (gdis) {
            orig_gdi = (SwapFn)gdis;
            if (patch_all_iat("gdi32.dll", gdis, (void *)hook_gdi))
                mode = 2;
        }
    }
    if (sh)
        sh->hook_mode = mode;
}

static DWORD WINAPI init_thread(LPVOID arg)
{
    wchar_t name[64];
    HANDLE map;
    (void)arg;
    tls_busy = TlsAlloc();
    wsprintfW(name, L"Local\\ScreenTranslatorGame_%lu", GetCurrentProcessId());
    map = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, ST_SIZE, name);
    if (!map)
        return 1;
    sh = (StShared *)MapViewOfFile(map, FILE_MAP_ALL_ACCESS, 0, 0, ST_SIZE);
    if (!sh)
        return 1;
    ov_buf = (BYTE *)sh + ST_HDR;
    cap_buf = (BYTE *)sh + ST_HDR + ST_BUF;
    sh->version = ST_VERSION;
    install_hooks();
    MemoryBarrier();
    sh->magic = (LONG)ST_MAGIC; /* последним: программа видит готовую память */
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved)
{
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        HANDLE t;
        DisableThreadLibraryCalls(inst);
        t = CreateThread(NULL, 0, init_thread, NULL, 0, NULL);
        if (t)
            CloseHandle(t);
    }
    return TRUE;
}
