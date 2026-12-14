/* Проверочная OpenGL-«игра» для CI: окно, заливка синим, SwapBuffers в цикле.
   Каждые полсекунды печатает цвет пикселя в центре переднего буфера (то, что видно на экране). */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <GL/gl.h>
#include <stdio.h>
#include <stdlib.h>

static LRESULT CALLBACK wp(HWND h, UINT m, WPARAM w, LPARAM l) { return DefWindowProcW(h, m, w, l); }

int main(int argc, char **argv)
{
    WNDCLASSW wc = {0};
    HWND wnd;
    HDC dc;
    PIXELFORMATDESCRIPTOR pfd = {sizeof(pfd), 1, PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER,
                                 PFD_TYPE_RGBA, 32};
    HGLRC ctx;
    DWORD t0 = GetTickCount(), last = 0;
    int secs = argc > 1 ? atoi(argv[1]) : 30;
    wc.lpfnWndProc = wp;
    wc.hInstance = GetModuleHandleW(NULL);
    wc.lpszClassName = L"gltest";
    RegisterClassW(&wc);
    wnd = CreateWindowW(L"gltest", L"gltest", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 50, 50, 400, 300, NULL, NULL,
                        wc.hInstance, NULL);
    dc = GetDC(wnd);
    SetPixelFormat(dc, ChoosePixelFormat(dc, &pfd), &pfd);
    ctx = wglCreateContext(dc);
    wglMakeCurrent(dc, ctx);
    printf("pid %lu\n", GetCurrentProcessId());
    fflush(stdout);
    while (GetTickCount() - t0 < (DWORD)secs * 1000) {
        MSG msg;
        while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        glClearColor(0, 0, 1, 1);
        glClear(GL_COLOR_BUFFER_BIT);
        SwapBuffers(dc);
        if (GetTickCount() - last > 500) {
            RECT rc;
            unsigned char px[4];
            last = GetTickCount();
            GetClientRect(wnd, &rc);
            glReadBuffer(GL_FRONT);
            glReadPixels(rc.right / 2, rc.bottom / 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, px);
            printf("px %d %d %d\n", px[0], px[1], px[2]);
            fflush(stdout);
        }
        Sleep(15);
    }
    return 0;
}
