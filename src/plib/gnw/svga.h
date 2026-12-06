#ifndef FALLOUT_PLIB_GNW_SVGA_H_
#define FALLOUT_PLIB_GNW_SVGA_H_

#include <SDL.h>

#include "fps_limiter.h"
#include "plib/gnw/rect.h"
#include "plib/gnw/svga_types.h"

namespace fallout {

extern Rect scr_size;
extern ScreenBlitFunc* scr_blit;

extern SDL_Window* gSdlWindow;
extern SDL_Surface* gSdlSurface;
extern SDL_Renderer* gSdlRenderer;
extern SDL_Texture* gSdlTexture;
extern SDL_Surface* gSdlTextureSurface;
extern FpsLimiter sharedFpsLimiter;

void GNW95_SetPaletteEntries(unsigned char* a1, int a2, int a3);
void GNW95_SetPalette(unsigned char* palette);
void GNW95_ShowRect(unsigned char* src, unsigned int src_pitch, unsigned int a3, unsigned int src_x, unsigned int src_y, unsigned int src_width, unsigned int src_height, unsigned int dest_x, unsigned int dest_y);

bool svga_init(VideoOptions* video_options);
void svga_exit();
int screenGetWidth();
int screenGetHeight();
void handleWindowSizeChanged();
void renderPresent();

// CE (agent): a strip to the right of the game picture, `width` window points
// wide (0 takes it away). The caller draws into the surface and says when it
// has changed. The surface is in screen pixels: `svga_panel_density` of them
// make one window point. `svga_panel_left` is where the strip begins, in
// the coordinates mouse events come in.
bool svga_panel_set(int width);
int svga_panel_density();
int svga_panel_left();
int svga_window_scale();
bool svga_window_fullscreen();
int svga_panel_width();
int svga_panel_room();
SDL_Surface* svga_panel_surface();
void svga_panel_updated();
bool svga_save_window(const char* path);

} // namespace fallout

#endif /* FALLOUT_PLIB_GNW_SVGA_H_ */
