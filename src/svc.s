/*
 * svc.s -- the only firmware service fmui.elf needs: get_lcd (0x1008d).
 *
 * This is the exact calling pattern used by primeLua/primetcc/DOOM: push
 * the argument block, push LR, issue the SVC.  The firmware dispatcher
 * finds the block through the pushed r0 and returns through the pushed LR.
 */
	.arm
	.syntax unified
	.text

	.globl hp_svc_getlcd
	.type  hp_svc_getlcd, %function
hp_svc_getlcd:
	push {r0}
	push {lr}
	svc 0x1008d
	.size hp_svc_getlcd, . - hp_svc_getlcd
