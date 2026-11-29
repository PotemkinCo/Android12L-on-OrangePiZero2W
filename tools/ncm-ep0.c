/* SPDX-License-Identifier: GPL-2.0-or-later
 * Read-only device-recipient EP0 diagnostics. No interface claim, configuration
 * change, driver detach, interrupt read or kernel-driver manipulation.
 */
#define _POSIX_C_SOURCE 200809L
#include <libusb.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <stdlib.h>
#define TRACE_SIZE 65536
static double monotonic_seconds(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}
static int save(const char *path, const unsigned char *data, size_t size)
{
    FILE *file = fopen(path, "wb");
    if (!file) { perror(path); return -1; }
    int failed = fwrite(data, 1, size, file) != size;
    if (fclose(file)) failed = 1;
    if (failed) perror(path);
    return failed ? -1 : 0;
}
static int failure(const char *operation, int code)
{
    fprintf(stderr, "%s: %s (%d). No interface claimed or driver detached.\n",
            operation, libusb_error_name(code), code);
    return 1;
}
int main(int argc, char **argv)
{
    libusb_context *ctx = NULL;
    libusb_device **list = NULL;
    libusb_device_handle *handle = NULL;
    unsigned char trace[TRACE_SIZE], descriptor[4096], selected = 0;
    int code, result = 1, found = 0, ctrl_alt = -1, data_alt = -1;
    if (argc == 2 && !strcmp(argv[1], "--probe")) {
        const struct libusb_version *v = libusb_get_version();
        printf("{\"backend\":\"native-libusb\",\"libusb\":\"%u.%u.%u\",\"device_access\":false}\n", v->major, v->minor, v->micro);
        return 0;
    }
    if (argc != 4 || strcmp(argv[1], "--read")) {
        fprintf(stderr, "Usage: ncm-ep0 --probe | --read TRACE.bin CONFIG.bin\n");
        return 2;
    }
    code = libusb_init(&ctx);
    if (code) return failure("libusb initialization", code);
    ssize_t count = libusb_get_device_list(ctx, &list);
    if (count < 0) { failure("USB enumeration", (int)count); goto done; }
    libusb_device *target = NULL;
    for (ssize_t i = 0; i < count; ++i) {
        struct libusb_device_descriptor d;
        if (!libusb_get_device_descriptor(list[i], &d) && d.idVendor == 0x1f3a && d.idProduct == 0xefeb) {
            target = list[i]; ++found;
        }
    }
    if (found != 1) {
        fprintf(stderr, "Expected exactly one live 1f3a:efeb device; found %d. No device opened.\n", found);
        goto done;
    }
    code = libusb_open(target, &handle);
    if (code) { failure("Opening 1f3a:efeb (permissions/exclusive driver access may prevent EP0)", code); goto done; }
    /* Descriptor reads do not select configuration or change alternate settings. */
    int size = libusb_control_transfer(handle, 0x80, 6, 0x0200, 0, descriptor, sizeof(descriptor), 1000);
    if (size < 9) { failure("Reading NCM configuration descriptor", size < 0 ? size : LIBUSB_ERROR_IO); goto done; }
    code = libusb_control_transfer(handle, 0x80, 8, 0, 0, &selected, 1, 1000);
    if (code != 1) selected = 0;
    unsigned char alt;
    code = libusb_control_transfer(handle, 0x81, 10, 0, 0, &alt, 1, 1000);
    if (code == 1) ctrl_alt = alt;
    code = libusb_control_transfer(handle, 0x81, 10, 0, 1, &alt, 1, 1000);
    if (code == 1) data_alt = alt;
    double deadline = monotonic_seconds() + 8;
    for (unsigned offset = 0; offset < TRACE_SIZE; offset += 1024) {
        if (monotonic_seconds() >= deadline) {
            fprintf(stderr, "EP0 diagnostic read exceeded its bounded deadline.\n"); goto done;
        }
        code = libusb_control_transfer(handle, 0xc0, 0x5a, offset, 0x4f50, trace + offset, 1024, 1000);
        if (code != 1024) { failure("Reading reserved trace window", code < 0 ? code : LIBUSB_ERROR_IO); goto done; }
    }
    if (save(argv[2], trace, sizeof(trace)) || save(argv[3], descriptor, size)) goto done;
    printf("{\"backend\":\"native-libusb\",\"usb_speed\":%d,\"selected_configuration\":%u,\"control_alt\":%d,\"data_alt\":%d,\"driver_detached\":false,\"interrupt_reads\":false}\n",
           libusb_get_device_speed(target), selected, ctrl_alt, data_alt);
    result = 0;
done:
    if (handle) libusb_close(handle);
    if (list) libusb_free_device_list(list, 1);
    libusb_exit(ctx);
    return result;
}
