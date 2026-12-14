/* Общая память между программой-переводчиком и библиотекой внутри игры.
   Имя: Local\ScreenTranslatorGame_<pid игры>. Все поля — 32-битные, little-endian. */
#pragma once
#include <windows.h>

#define ST_MAGIC 0x564F5453u /* 'STOV' */
#define ST_VERSION 1
#define ST_MAXW 3840
#define ST_MAXH 2160
#define ST_HDR 256
#define ST_BUF (ST_MAXW * ST_MAXH * 4)
#define ST_SIZE (ST_HDR + 2 * ST_BUF)

typedef struct {
    volatile LONG magic;      /* 0  */
    volatile LONG version;    /* 4  */
    volatile LONG game_w;     /* 8   размер кадра игры (клиентская область) */
    volatile LONG game_h;     /* 12 */
    volatile LONG frames;     /* 16  счётчик кадров игры */
    volatile LONG ov_seq;     /* 20  программа: номер новой картинки перевода */
    volatile LONG ov_ack;     /* 24  библиотека: картинку с этим номером забрала */
    volatile LONG ov_w;       /* 28 */
    volatile LONG ov_h;       /* 32 */
    volatile LONG ov_on;      /* 36  программа: показывать перевод */
    volatile LONG cap_req;    /* 40  программа: нужен снимок кадра с этим номером */
    volatile LONG cap_done;   /* 44  библиотека: снимок с этим номером готов */
    volatile LONG cap_w;      /* 48 */
    volatile LONG cap_h;      /* 52 */
    volatile LONG hook_mode;  /* 56  1 — перехват в начале функции, 2 — через таблицу импорта */
    volatile LONG error;      /* 60  последняя ошибка Windows внутри библиотеки */
    volatile LONG app_beat;   /* 64  программа: GetTickCount() — жива ли программа */
    volatile LONG client_x;   /* 68  где клиентская область игры на рабочем столе */
    volatile LONG client_y;   /* 72 */
    volatile LONG gl_ok;      /* 76  своё OpenGL-окружение создано */
} StShared;
/* С ST_HDR — картинка перевода (BGRA, premultiplied, сверху вниз),
   с ST_HDR + ST_BUF — снимок кадра (BGRA, снизу вверх, как отдаёт glReadPixels). */
