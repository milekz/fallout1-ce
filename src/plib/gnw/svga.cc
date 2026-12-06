#include <string.h>

#include "plib/gnw/svga.h"

#include "plib/gnw/gnw.h"
#include "plib/gnw/grbuf.h"
#include "plib/gnw/mouse.h"
#include "plib/gnw/winmain.h"

namespace fallout {

static bool createRenderer(int width, int height);
static void destroyRenderer();

// screen rect
Rect scr_size;

// 0x6ACA18
ScreenBlitFunc* scr_blit = GNW95_ShowRect;

SDL_Window* gSdlWindow = NULL;
SDL_Surface* gSdlSurface = NULL;
SDL_Renderer* gSdlRenderer = NULL;
SDL_Texture* gSdlTexture = NULL;
SDL_Surface* gSdlTextureSurface = NULL;

// TODO: Remove once migration to update-render cycle is completed.
FpsLimiter sharedFpsLimiter;

// 0x4CB310
void GNW95_SetPaletteEntries(unsigned char* palette, int start, int count)
{
    if (gSdlSurface != NULL && gSdlSurface->format->palette != NULL) {
        SDL_Color colors[256];

        if (count != 0) {
            for (int index = 0; index < count; index++) {
                colors[index].r = palette[index * 3] << 2;
                colors[index].g = palette[index * 3 + 1] << 2;
                colors[index].b = palette[index * 3 + 2] << 2;
                colors[index].a = 255;
            }
        }

        SDL_SetPaletteColors(gSdlSurface->format->palette, colors, start, count);
        SDL_BlitSurface(gSdlSurface, NULL, gSdlTextureSurface, NULL);
    }
}

// 0x4CB568
void GNW95_SetPalette(unsigned char* palette)
{
    if (gSdlSurface != NULL && gSdlSurface->format->palette != NULL) {
        SDL_Color colors[256];

        for (int index = 0; index < 256; index++) {
            colors[index].r = palette[index * 3] << 2;
            colors[index].g = palette[index * 3 + 1] << 2;
            colors[index].b = palette[index * 3 + 2] << 2;
            colors[index].a = 255;
        }

        SDL_SetPaletteColors(gSdlSurface->format->palette, colors, 0, 256);
        SDL_BlitSurface(gSdlSurface, NULL, gSdlTextureSurface, NULL);
    }
}

// 0x4CB850
void GNW95_ShowRect(unsigned char* src, unsigned int srcPitch, unsigned int a3, unsigned int srcX, unsigned int srcY, unsigned int srcWidth, unsigned int srcHeight, unsigned int destX, unsigned int destY)
{
    buf_to_buf(src + srcPitch * srcY + srcX, srcWidth, srcHeight, srcPitch, (unsigned char*)gSdlSurface->pixels + gSdlSurface->pitch * destY + destX, gSdlSurface->pitch);

    SDL_Rect srcRect;
    srcRect.x = destX;
    srcRect.y = destY;
    srcRect.w = srcWidth;
    srcRect.h = srcHeight;

    SDL_Rect destRect;
    destRect.x = destX;
    destRect.y = destY;
    SDL_BlitSurface(gSdlSurface, &srcRect, gSdlTextureSurface, &destRect);
}

// CE (agent): a strip to the right of the game picture. The game itself
// knows nothing about it: it keeps drawing its own frame, which lands in the
// left part of a wider window.
static int gScale = 1;
static bool gFullscreen = false;
static int gPanelWidth = 0;
static int gPanelDensity = 1;
static bool gPanelDirty = false;
static SDL_Texture* gPanelTexture = NULL;
static SDL_Surface* gPanelSurface = NULL;

bool svga_init(VideoOptions* video_options)
{
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "opengl");

    gScale = video_options->scale > 0 ? video_options->scale : 1;
    gFullscreen = video_options->fullscreen;

    if (SDL_InitSubSystem(SDL_INIT_VIDEO) != 0) {
        return false;
    }

    // CE (agent): with SDL_VIDEODRIVER=dummy the game runs with no window at
    // all, for tests that must not show up on anybody's screen. That driver
    // has no OpenGL: the picture is drawn in memory instead.
    const char* videoDriver = SDL_GetCurrentVideoDriver();
    bool windowless = videoDriver != NULL && strcmp(videoDriver, "dummy") == 0;
    if (windowless) {
        SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    }

    Uint32 windowFlags = (windowless ? 0 : SDL_WINDOW_OPENGL) | SDL_WINDOW_ALLOW_HIGHDPI;

    if (video_options->fullscreen) {
        windowFlags |= SDL_WINDOW_FULLSCREEN;
    }

    gSdlWindow = SDL_CreateWindow(GNW95_title, SDL_WINDOWPOS_UNDEFINED, SDL_WINDOWPOS_UNDEFINED,
        video_options->width * video_options->scale,
        video_options->height * video_options->scale,
        windowFlags);
    if (gSdlWindow == NULL) {
        return false;
    }

    if (!createRenderer(video_options->width, video_options->height)) {
        destroyRenderer();

        SDL_DestroyWindow(gSdlWindow);
        gSdlWindow = NULL;

        return false;
    }

    gSdlSurface = SDL_CreateRGBSurface(0,
        video_options->width,
        video_options->height,
        8,
        0,
        0,
        0,
        0);
    if (gSdlSurface == NULL) {
        destroyRenderer();

        SDL_DestroyWindow(gSdlWindow);
        gSdlWindow = NULL;
    }

    SDL_Color colors[256];
    for (int index = 0; index < 256; index++) {
        colors[index].r = index;
        colors[index].g = index;
        colors[index].b = index;
        colors[index].a = 255;
    }

    SDL_SetPaletteColors(gSdlSurface->format->palette, colors, 0, 256);

    scr_size.ulx = 0;
    scr_size.uly = 0;
    scr_size.lrx = video_options->width - 1;
    scr_size.lry = video_options->height - 1;

    mouse_blit_trans = NULL;
    scr_blit = GNW95_ShowRect;
    mouse_blit = GNW95_ShowRect;

    return true;
}

void svga_exit()
{
    destroyRenderer();

    if (gPanelSurface != NULL) {
        SDL_FreeSurface(gPanelSurface);
        gPanelSurface = NULL;
    }
    gPanelWidth = 0;

    if (gSdlWindow != NULL) {
        SDL_DestroyWindow(gSdlWindow);
        gSdlWindow = NULL;
    }

    SDL_QuitSubSystem(SDL_INIT_VIDEO);
}

int screenGetWidth()
{
    // TODO: Make it on par with _xres;
    return rectGetWidth(&scr_size);
}

int screenGetHeight()
{
    // TODO: Make it on par with _yres.
    return rectGetHeight(&scr_size);
}

static bool createRenderer(int width, int height)
{
    gSdlRenderer = SDL_CreateRenderer(gSdlWindow, -1, 0);
    if (gSdlRenderer == NULL) {
        return false;
    }

    // CE (agent): with the side panel the window is laid out in its own
    // points, so that the panel text is not blown up with the game picture.
    if (gPanelWidth > 0) {
        if (SDL_RenderSetLogicalSize(gSdlRenderer, width * gScale + gPanelWidth, height * gScale) != 0) {
            return false;
        }

        if (gPanelSurface != NULL) {
            gPanelTexture = SDL_CreateTexture(gSdlRenderer, SDL_PIXELFORMAT_RGB888, SDL_TEXTUREACCESS_STREAMING, gPanelSurface->w, gPanelSurface->h);
        }
        if (gPanelTexture == NULL) {
            return false;
        }
        gPanelDirty = true;
    } else if (SDL_RenderSetLogicalSize(gSdlRenderer, width, height) != 0) {
        return false;
    }

    gSdlTexture = SDL_CreateTexture(gSdlRenderer, SDL_PIXELFORMAT_RGB888, SDL_TEXTUREACCESS_STREAMING, width, height);
    if (gSdlTexture == NULL) {
        return false;
    }

    Uint32 format;
    if (SDL_QueryTexture(gSdlTexture, &format, NULL, NULL, NULL) != 0) {
        return false;
    }

    gSdlTextureSurface = SDL_CreateRGBSurfaceWithFormat(0, width, height, SDL_BITSPERPIXEL(format), format);
    if (gSdlTextureSurface == NULL) {
        return false;
    }

    return true;
}

static void destroyRenderer()
{
    if (gPanelTexture != NULL) {
        SDL_DestroyTexture(gPanelTexture);
        gPanelTexture = NULL;
    }

    if (gSdlTextureSurface != NULL) {
        SDL_FreeSurface(gSdlTextureSurface);
        gSdlTextureSurface = NULL;
    }

    if (gSdlTexture != NULL) {
        SDL_DestroyTexture(gSdlTexture);
        gSdlTexture = NULL;
    }

    if (gSdlRenderer != NULL) {
        SDL_DestroyRenderer(gSdlRenderer);
        gSdlRenderer = NULL;
    }
}

void handleWindowSizeChanged()
{
    destroyRenderer();
    createRenderer(screenGetWidth(), screenGetHeight());
}

static void renderCompose()
{
    SDL_UpdateTexture(gSdlTexture, NULL, gSdlTextureSurface->pixels, gSdlTextureSurface->pitch);
    SDL_RenderClear(gSdlRenderer);

    if (gPanelTexture != NULL && gPanelSurface != NULL) {
        if (gPanelDirty) {
            SDL_UpdateTexture(gPanelTexture, NULL, gPanelSurface->pixels, gPanelSurface->pitch);
            gPanelDirty = false;
        }

        SDL_Rect gameRect = { 0, 0, screenGetWidth() * gScale, screenGetHeight() * gScale };
        SDL_RenderCopy(gSdlRenderer, gSdlTexture, NULL, &gameRect);

        SDL_Rect panelRect = { gameRect.w, 0, gPanelWidth, gameRect.h };
        SDL_RenderCopy(gSdlRenderer, gPanelTexture, NULL, &panelRect);
    } else {
        SDL_RenderCopy(gSdlRenderer, gSdlTexture, NULL, NULL);
    }
}

void renderPresent()
{
    renderCompose();
    SDL_RenderPresent(gSdlRenderer);
}

int svga_panel_room()
{
    if (gSdlWindow == NULL) {
        return 0;
    }

    // What is left of the screen beside the game picture.
    SDL_Rect bounds;
    int display = SDL_GetWindowDisplayIndex(gSdlWindow);
    if (display < 0 || SDL_GetDisplayUsableBounds(display, &bounds) != 0) {
        return 0;
    }

    return bounds.w - screenGetWidth() * gScale;
}

bool svga_panel_set(int width)
{
    if (gSdlWindow == NULL || gSdlRenderer == NULL) {
        return false;
    }

    if (width < 0) {
        width = 0;
    }

    if (width == gPanelWidth) {
        return true;
    }

    int gameWidth = screenGetWidth() * gScale;
    int gameHeight = screenGetHeight() * gScale;

    if (gPanelSurface != NULL) {
        SDL_FreeSurface(gPanelSurface);
        gPanelSurface = NULL;
    }

    // The panel is drawn in the pixels of the screen, which on a dense
    // display are smaller than the window's points: letters can then grow
    // in steps finer than a whole point.
    int windowWidth = 0;
    int pixelWidth = 0;
    SDL_GetWindowSize(gSdlWindow, &windowWidth, NULL);
    SDL_GetRendererOutputSize(gSdlRenderer, &pixelWidth, NULL);
    gPanelDensity = windowWidth > 0 ? (pixelWidth + windowWidth / 2) / windowWidth : 1;
    if (gPanelDensity < 1) {
        gPanelDensity = 1;
    }

    // The renderer is made anew for the new layout below.
    destroyRenderer();

    if (!gFullscreen) {
        // Keep the left edge where it is, unless the wider window would
        // stick out of the screen.
        int x;
        int y;
        SDL_GetWindowPosition(gSdlWindow, &x, &y);
        SDL_SetWindowSize(gSdlWindow, gameWidth + width, gameHeight);

        SDL_Rect bounds;
        int display = SDL_GetWindowDisplayIndex(gSdlWindow);
        if (display >= 0 && SDL_GetDisplayUsableBounds(display, &bounds) == 0) {
            if (x + gameWidth + width > bounds.x + bounds.w) {
                x = bounds.x + bounds.w - (gameWidth + width);
            }
            if (x < bounds.x) {
                x = bounds.x;
            }
        }
        SDL_SetWindowPosition(gSdlWindow, x, y);
    }

    if (width > 0) {
        gPanelSurface = SDL_CreateRGBSurfaceWithFormat(0, width * gPanelDensity, gameHeight * gPanelDensity, 32, SDL_PIXELFORMAT_RGB888);
        if (gPanelSurface == NULL) {
            width = 0;
        } else {
            SDL_FillRect(gPanelSurface, NULL, 0);
        }
    }

    gPanelWidth = width;

    return createRenderer(screenGetWidth(), screenGetHeight());
}

int svga_panel_density()
{
    return gPanelDensity;
}

int svga_panel_left()
{
    return screenGetWidth() * gScale;
}

int svga_window_scale()
{
    return gScale;
}

bool svga_window_fullscreen()
{
    return gFullscreen;
}

int svga_panel_width()
{
    return gPanelSurface != NULL ? gPanelWidth : 0;
}

SDL_Surface* svga_panel_surface()
{
    return gPanelSurface;
}

void svga_panel_updated()
{
    gPanelDirty = true;
}

bool svga_save_window(const char* path)
{
    if (gSdlRenderer == NULL) {
        return false;
    }

    int width;
    int height;
    if (SDL_GetRendererOutputSize(gSdlRenderer, &width, &height) != 0) {
        return false;
    }

    SDL_Surface* shot = SDL_CreateRGBSurfaceWithFormat(0, width, height, 32, SDL_PIXELFORMAT_ARGB8888);
    if (shot == NULL) {
        return false;
    }

    // Read the frame back before it is shown: after that the buffer is gone.
    renderCompose();
    bool ok = SDL_RenderReadPixels(gSdlRenderer, NULL, SDL_PIXELFORMAT_ARGB8888, shot->pixels, shot->pitch) == 0;
    SDL_RenderPresent(gSdlRenderer);

    if (ok) {
        ok = SDL_SaveBMP(shot, path) == 0;
    }

    SDL_FreeSurface(shot);
    return ok;
}

} // namespace fallout
