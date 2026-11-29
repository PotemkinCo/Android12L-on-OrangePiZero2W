#!/usr/bin/env python3
"""CI-only native harnesses executing the actual patched kernel C functions.

This is not a USB hardware emulator. It exercises notification sequencing and
PIO FIFO ownership/ACK boundaries with a deterministic fake endpoint backend.
"""
from pathlib import Path
import subprocess
import tempfile
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from ncm_packet_framing import completed_transfers

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / 'build/android-kernel-src'
COMMON = r'''
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>
#include <stdio.h>
#include <errno.h>
#include <assert.h>
#include <stdlib.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint32_t __le32;
typedef int __s32;
#define cpu_to_le16(x) (x)
#define cpu_to_le32(x) (x)
#define le16_to_cpu(x) (x)
#define opi_usb_trace(...) ((void)0)
#define spin_lock_irqsave(lock, flags) ((flags)=0)
#define spin_unlock_irqrestore(lock, flags) ((void)(flags))
#define container_of(ptr,type,member) ((type *)((char *)(ptr)-offsetof(type,member)))
'''
NCM = r'''
#define NCM_NOTIFY_NONE 0
#define NCM_NOTIFY_CONNECT 1
#define NCM_NOTIFY_SPEED 2
#define NCM_STATUS_BYTECOUNT 16
#define USB_CDC_NOTIFY_SPEED_CHANGE 0x2a
#define USB_CDC_NOTIFY_NETWORK_CONNECTION 0
#define GFP_KERNEL 0
#define ESHUTDOWN 108
struct work_struct { int dummy; };
struct delayed_work { struct work_struct work; };
#define to_delayed_work(w) container_of(w,struct delayed_work,work)
#define msecs_to_jiffies(x) (x)
#define system_wq 0
static unsigned scheduled;
#define mod_delayed_work(a,b,c) (++scheduled)
struct usb_ep { bool enabled; };
struct usb_request { void *buf; unsigned length, actual, zero; int status; void *context; };
struct usb_cdc_notification { u8 bmRequestType,bNotificationType; uint16_t wValue,wIndex,wLength; };
struct gadget { int dummy; };
struct cdev { struct gadget *gadget; };
struct config { struct cdev *cdev; };
struct port { struct { struct config *config; } func; };
struct f_ncm {
 struct port port; struct delayed_work notify_work;
 struct usb_ep *notify; struct usb_request *notify_req;
 bool notify_enabled,data_active,pending_speed,pending_connect,is_open;
 u8 inflight_state,notify_retries,ctrl_id;
 u32 notify_generation,submit_generation; int notify_count,lock;
};
#define atomic_read(p) (*(p))
#define atomic_set(p,v) (*(p)=(v))
static unsigned ncm_bitrate(struct gadget *g) { return 480000000; }
static int calls, queue_error;
static unsigned char submitted[16];
static int usb_ep_queue(struct usb_ep *ep, struct usb_request *req, int flags) {
 ++calls; memcpy(submitted,req->buf,req->length); return queue_error;
}
'''
NCM_TEST = r'''
static void tick(struct f_ncm *n) { ncm_notify_worker(&n->notify_work.work); }
static void ack(struct f_ncm *n) {
 n->notify_req->status=0; n->notify_req->actual=n->notify_req->length;
 ncm_notify_complete(n->notify,n->notify_req);
}
int main(void) {
 unsigned char buf[16]; struct usb_request req={.buf=buf};
 struct usb_ep ep={.enabled=true}; struct cdev cdev={0}; struct config cfg={&cdev};
 struct f_ncm n={.notify=&ep,.notify_req=&req,.notify_enabled=true,.is_open=true};
 n.port.func.config=&cfg; req.context=&n;
 // open-before-alt: no connected=1 at alt 0, despite an open netdev.
 ncm_notify(&n); tick(&n); assert(submitted[1]==0x2a); ack(&n);
 tick(&n); assert(submitted[1]==0 && submitted[2]==0); ack(&n);
 // alt-before-open and repeated requests cannot starve CONNECT.
 n.is_open=false; n.data_active=true; ncm_notify(&n); tick(&n);
 n.is_open=true; for(int i=0;i<50;i++) ncm_notify(&n);
 int before=calls; tick(&n); assert(calls==before); // in-flight buffer immutable
 ack(&n); tick(&n); assert(submitted[1]==0 && submitted[2]==1);
 // A state change while CONNECT is in flight must deliver the latest state.
 n.data_active=false; ncm_notify(&n); ack(&n); tick(&n);
 assert(submitted[1]==0 && submitted[2]==0); ack(&n);
 // Transient failures retry the same SPEED up to the bounded limit.
 queue_error=-EAGAIN; ncm_notify(&n); before=calls;
 for(int i=0;i<20;i++) tick(&n);
 assert(calls-before==5 && n.notify_retries==5 && n.pending_speed);
 queue_error=0; ncm_notify(&n); tick(&n); ack(&n); tick(&n); ack(&n);
 n.notify_enabled=false; ncm_notify(&n); before=calls; tick(&n); assert(calls==before);
 puts("Actual f_ncm worker: ordering, starvation, alt/open, dirty state, retries and disable PASS");
}
'''
PIO = r'''
#define USB_ENDPOINT_XFERTYPE_MASK 3
#define USB_ENDPOINT_XFER_INT 3
#define USB_DIR_IN 0x80
#define USBC_EP_TYPE_TX 1
#define USBC_EP_TYPE_EP0 0
#define EP0_IDLE 0
#define min(a,b) ((a)<(b)?(a):(b))
#define prefetch(x) ((void)0)
#define udelay(x) ((void)0)
#define __iomem
#define DMSG_DBG_UDC(...) ((void)0)
#define DMSG_INFO(...) ((void)0)
#define DMSG_PANIC(...) ((void)0)
struct sunxi_udc_request { struct { unsigned length,actual,zero; void *buf; int status; } req; };
struct sunxi_udc_ep { u8 bEndpointAddress,bmAttributes; struct { unsigned maxpacket; } ep; struct { int ep0state; } *dev; };
static struct { int usb_bsp_hdle; } g_sunxi_udc_io;
static int g_write_debug,busy,done,oldindex,writes;
static unsigned char fifo[64];
static unsigned packet_lengths[16];
static u8 USBC_GetActiveEp(int h) { return oldindex; }
static void USBC_SelectActiveEp(int h,u8 i) { oldindex=i; }
static void *USBC_SelectFIFO(int h,u32 i) { return fifo; }
static u32 USBC_Dev_IsWriteDataReady(int h,int ep) { return busy; }
static void USBC_WritePacket(int h,void *f,unsigned len,void *buf) {
 assert(!busy); packet_lengths[writes] = len; memcpy(f,buf,len); writes++;
}
static int USBC_Dev_WriteDataStatus(int h,int ep,int last) { busy=1; return 0; }
static void sunxi_udc_done(struct sunxi_udc_ep *ep,struct sunxi_udc_request *r,int status) { done++; }
'''
PIO_TEST = r'''
int main(void) {
 unsigned char speed[16],connect[8]; memset(speed,0x2a,16); memset(connect,1,8);
 struct sunxi_udc_ep ep={.bEndpointAddress=0x84,.bmAttributes=3,.ep={NCM_NOTIFY_MAXPACKET}};
 struct sunxi_udc_request r={.req={.length=16,.buf=speed}};
 assert(pio_write_fifo(&ep,&r)==0 && busy && done==0 && writes==1);
 // A busy FIFO cannot be overwritten or reported consumed.
 assert(pio_write_fifo(&ep,&r)==0 && done==0 && writes==1 && !memcmp(fifo,speed,16));
 busy=0; // host ACK/TX interrupt backend
 assert(pio_write_fifo(&ep,&r)==1 && done==1 && writes==1);
 r.req.length=8; r.req.actual=0; r.req.buf=connect;
 assert(pio_write_fifo(&ep,&r)==0 && done==1 && busy && writes==2);
 assert(!memcmp(fifo,connect,8)); busy=0;
 assert(pio_write_fifo(&ep,&r)==1 && done==2);
 puts("Actual sunxi PIO: 16/8 byte notifications, busy FIFO and ACK ownership PASS");
 printf("PIO packets: %u,%u maxpacket=%u\n", packet_lengths[0], packet_lengths[1], NCM_NOTIFY_MAXPACKET);
}
'''


def check_fifo_layout():
    """Preprocess the actual vendor layout for H616 and an 8 KiB SoC in CI."""
    header = (SOURCE / 'drivers/usb/sunxi_usb/include/sunxi_udc.h').read_text()
    layout = header[re.search(r'static const char\s+ep0name', header).start():header.index('static const int ep_fifo_in')]
    with tempfile.TemporaryDirectory(prefix='opi-fifo-layout-') as directory:
        path = Path(directory) / 'layout.c'
        path.write_text(layout)
        for arch, limit, ep4, ep5 in [('SUN50IW9', 4096, 3584, False),
                                       ('SUN50IW1', 8192, 5632, True)]:
            text = subprocess.check_output(['cc', '-E', '-P', '-DCONFIG_ARCH_'+arch+'=1', str(path)], text=True)
            entries = re.findall(r'\{(ep\w+),\s*(\d+),\s*(\d+),\s*([01])\}', text)
            assert entries
            end = 0
            for name, address, size, double in entries:
                address, size = int(address), int(size)
                assert address >= end and address + size <= limit, (arch, name, address, size)
                end = address + size  # table size includes both banks
            assert next(int(a) for n,a,z,d in entries if n == 'ep4_int_name') == ep4
            assert any(n == 'ep5in_bulk_name' for n,a,z,d in entries) == ep5
            print(arch, 'actual FIFO table fits', limit, 'bytes; EP4 at', ep4, 'PASS')


def main():
    check_fifo_layout()
    ncm = (SOURCE / 'drivers/usb/gadget/function/f_ncm.c').read_text()
    packet = int(re.search(r'#define\s+NCM_NOTIFY_MAXPACKET\s+(\d+)', ncm).group(1))
    ncm = ncm[ncm.index('static void ncm_notify_schedule'):ncm.index('static void ncm_ep0out_complete')]
    pio = (SOURCE / 'drivers/usb/sunxi_usb/udc/sunxi_udc.c').read_text()
    pio = pio[pio.index('static inline int sunxi_udc_write_packet'):pio.index('static int dma_write_fifo')]
    with tempfile.TemporaryDirectory(prefix='opi-ncm-harness-') as directory:
        for name, code in [('ncm', COMMON + NCM + ncm + NCM_TEST),
                           ('pio', COMMON + '\n#define NCM_NOTIFY_MAXPACKET ' + str(packet) + '\n' + PIO + pio + PIO_TEST)]:
            source = Path(directory) / (name + '.c')
            binary = source.with_suffix('')
            source.write_text(code)
            subprocess.run(['cc', '-std=gnu11', '-O1', '-g', '-fsanitize=address,undefined',
                            '-fno-omit-frame-pointer', str(source), '-o', str(binary)], check=True)
            output = subprocess.check_output([str(binary)], text=True)
            print(output, end='')
            if name == 'pio':
                match = re.search(r'PIO packets: (\d+),(\d+) maxpacket=(\d+)', output)
                lengths = [int(match[1]), int(match[2])]
                assert int(match[3]) == 32
                for host_size in [16, 32, 64, 256]:
                    assert completed_transfers(lengths, packet, host_size) == ([16, 8], 0)
                assert completed_transfers(lengths, 16, 64) == ([24], 0)
                print('Actual PIO packet lengths: separate host transfers at read sizes 16/32/64/256 PASS; old MPS16 coalescing scenario reproduced')


if __name__ == '__main__':
    main()
