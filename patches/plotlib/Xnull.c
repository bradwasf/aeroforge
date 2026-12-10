/*
 * Xnull.c — headless replacement for the Xplot11 X11 window driver (Xwin2.c) used by
 * AVL 3.52 and XFOIL 6.99 (plotlib by H. Youngren and M. Drela, LGPL-2.0-or-later).
 *
 * AeroForge drives AVL and XFOIL non-interactively through command files on stdin and never
 * opens a screen window. Xplot11 calls the C entry points below (GWX*) for all screen
 * graphics; PostScript hardcopy is written by ps_subs.f and does not use this file. This
 * driver implements every entry point as a no-op that reports a fixed, valid virtual screen,
 * so the programs link without libX11 and run without a display server.
 *
 * Entry-point list and argument signatures: Xwin2.c of the AVL 3.52 plotlib (the XFOIL 6.99
 * plotlib uses the same set). Fortran passes arguments by reference; with -DUNDERSCORE the
 * symbols carry a trailing underscore, as in Xwin2.c. Hidden CHARACTER length arguments are
 * declared as `int` like the original (gfortran passes size_t; unused here).
 *
 * Copyright (C) 2026 AeroForge contributors.
 * This file is free software; you can redistribute it and/or modify it under the terms of the
 * GNU Library General Public License as published by the Free Software Foundation; either
 * version 2 of the License, or (at your option) any later version (same terms as plotlib).
 */

#ifdef UNDERSCORE
#define MSKBITS          mskbits_
#define GWXREVFLAG       gwxrevflag_
#define GWXOPEN          gwxopen_
#define GWXWINOPEN       gwxwinopen_
#define GWXCLEAR         gwxclear_
#define GWXSTATUS        gwxstatus_
#define GWXRESIZE        gwxresize_
#define GWXRESET         gwxreset_
#define GWXCLOSE         gwxclose_
#define GWXFLUSH         gwxflush_
#define GWXLINE          gwxline_
#define GWXDASH          gwxdash_
#define GWXCURS          gwxcurs_
#define GWXCURSC         gwxcursc_
#define GWXPEN           gwxpen_
#define GWXDESTROY       gwxdestroy_
#define GWXLINEZ         gwxlinez_
#define GWXPOLY          gwxpoly_
#define GWXSTRING        gwxstring_
#define GWXSETCOLOR      gwxsetcolor_
#define GWXSETBGCOLOR    gwxsetbgcolor_
#define GWXCOLORNAME2RGB gwxcolorname2rgb_
#define GWXALLOCRGBCOLOR gwxallocrgbcolor_
#define GWXFREECOLOR     gwxfreecolor_
#define GWXDISPLAYBUFFER gwxdisplaybuffer_
#define GWXDRAWTOBUFFER  gwxdrawtobuffer_
#define GWXDRAWTOWINDOW  gwxdrawtowindow_
#endif

/* Virtual screen reported to plotlib (pixels, colour depth). Any positive values work. */
#define XNULL_W 1024
#define XNULL_H 768
#define XNULL_DEPTH 24

void GWXREVFLAG(int *revflag) { (void)revflag; }

void GWXOPEN(int *xsizeroot, int *ysizeroot, int *depth)
{
  *xsizeroot = XNULL_W;
  *ysizeroot = XNULL_H;
  *depth = XNULL_DEPTH;
}

void GWXWINOPEN(int *xstart, int *ystart, int *xsize, int *ysize)
{
  (void)xstart; (void)ystart; (void)xsize; (void)ysize;
}

void GWXCLEAR(void) {}

void GWXSTATUS(unsigned int *xstart, unsigned int *ystart, unsigned int *xsize,
               unsigned int *ysize)
{
  *xstart = 0;
  *ystart = 0;
  *xsize = XNULL_W;
  *ysize = XNULL_H;
}

void GWXCLOSE(void) {}
void GWXDESTROY(void) {}
void GWXFLUSH(void) {}
void GWXDISPLAYBUFFER(void) {}
void GWXDRAWTOBUFFER(void) {}
void GWXDRAWTOWINDOW(void) {}
void GWXRESET(void) {}

void GWXLINE(int *x1, int *y1, int *x2, int *y2) { (void)x1; (void)y1; (void)x2; (void)y2; }

void GWXRESIZE(int *x, int *y) { (void)x; (void)y; }

void GWXLINEZ(int *ix, int *iy, int *n) { (void)ix; (void)iy; (void)n; }

void GWXPOLY(int *x_coord, int *y_coord, int *n_coord)
{
  (void)x_coord; (void)y_coord; (void)n_coord;
}

void GWXSETCOLOR(int *pixel) { (void)pixel; }
void GWXSETBGCOLOR(int *pixel) { (void)pixel; }

void GWXCOLORNAME2RGB(int *red, int *grn, int *blu, int *nc, char *colorname, int len)
{
  /* No colour database: report black. plotlib only uses the result for screen colours. */
  (void)nc; (void)colorname; (void)len;
  *red = 0;
  *grn = 0;
  *blu = 0;
}

void GWXALLOCRGBCOLOR(int *red, int *grn, int *blu, int *ic)
{
  /* Pack to a 24-bit pixel value, as a TrueColor visual would. */
  *ic = ((*red & 255) << 16) | ((*grn & 255) << 8) | (*blu & 255);
}

void GWXFREECOLOR(int *pix) { (void)pix; }

void GWXSTRING(int *x, int *y, char *string, int *length)
{
  (void)x; (void)y; (void)string; (void)length;
}

void GWXDASH(int *lmask) { (void)lmask; }
void GWXPEN(int *ipen) { (void)ipen; }

/* Cursor input is never requested in batch use (graphics are disabled with PLOP G in AVL and
 * are not entered in XFOIL scripts). Return the origin with no button so that a stray call
 * cannot block. */
void GWXCURS(int *x, int *y, int *state)
{
  *x = 0;
  *y = 0;
  *state = 0;
}

void GWXCURSC(int *x, int *y, int *btn)
{
  *x = 0;
  *y = 0;
  *btn = 0;
}

/* Converts an integer dash mask to dash lengths in Xwin2.c; nothing is drawn here. */
void MSKBITS(int *mask, int *ibits, int *ndash)
{
  (void)mask; (void)ibits;
  *ndash = 0;
}
