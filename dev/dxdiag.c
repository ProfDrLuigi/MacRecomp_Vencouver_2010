#include "win32hle.h"

#include <string.h>

/* The game reads only the DirectX version from DxDiag_SystemInfo. Register
 * the provider after the host has loaded its pinned Direct3D 9 backend. */
extern int cnc_guest_readable(uint32_t, uint64_t);
extern int cnc_guest_readwrite(uint32_t, uint64_t);

enum { POINTER_ERROR = 0x80004003u, INVALID_ARGUMENT = 0x80070057u,
       OUT_OF_MEMORY = 0x8007000eu, NO_INTERFACE = 0x80004002u };
static uint32_t provider_vtable, container_vtable;
static const uint8_t provider_iid[] = {
    0xb0,0x4c,0x6b,0x9c,0xf8,0x23,0xcc,0x49,0xa3,0xed,0x45,0xa5,0x50,0x00,0xa6,0xd2
};
static const uint8_t unknown_iid[] = {
    0,0,0,0,0,0,0,0,0xc0,0,0,0,0,0,0,0x46
};

static int name_matches(uint32_t address, const char *name) {
    for (size_t i = 0; i <= strlen(name); i++) {
        uint64_t cell = (uint64_t)address + 2 * i;
        uint16_t code_unit;
        if (cell >= UINT32_MAX || !cnc_guest_readable((uint32_t)cell, sizeof code_unit)) {
            return 0;
        }
        memcpy(&code_unit, hle_ptr((uint32_t)cell), sizeof code_unit);
        if (code_unit != (unsigned char)name[i]) {
            return 0;
        }
    }
    return 1;
}

static int store_dword(uint32_t address, uint32_t value) {
    if (!cnc_guest_readwrite(address, sizeof value)) {
        return 0;
    }
    memcpy(hle_ptr(address), &value, sizeof value);
    return 1;
}

static void initialize(void) {
    if (!cnc_guest_readable(A32(1), 16)) {
        RET(POINTER_ERROR, 2);
    }
    RET(0, 2);
}

static void get_root(void) {
    if (!cnc_guest_readwrite(A32(1), 4)) {
        RET(POINTER_ERROR, 2);
    }
    uint32_t root = hle_com_new(container_vtable, 12);
    store_dword(A32(1), root);
    RET(root ? 0 : OUT_OF_MEMORY, 2);
}

static void child_count(void) {
    RET(store_dword(A32(1), 1) ? 0 : POINTER_ERROR, 2);
}

static void enum_child(void) {
    static const uint16_t name[] = {
        'D','x','D','i','a','g','_','S','y','s','t','e','m','I','n','f','o',0
    };
    if (A32(1) || A32(3) < sizeof name / sizeof *name || !cnc_guest_readwrite(A32(2), sizeof name)) {
        RET(INVALID_ARGUMENT, 4);
    }
    memcpy(hle_ptr(A32(2)), name, sizeof name);
    RET(0, 4);
}

static void get_child(void) {
    if (!name_matches(A32(1), "DxDiag_SystemInfo") || !cnc_guest_readwrite(A32(2), 4)) {
        RET(INVALID_ARGUMENT, 3);
    }
    uint32_t child = hle_com_new(container_vtable, 12);
    store_dword(A32(2), child);
    RET(child ? 0 : OUT_OF_MEMORY, 3);
}

static void property_count(void) {
    RET(store_dword(A32(1), 3) ? 0 : POINTER_ERROR, 2);
}

static void enum_property(void) {
    static const char *names[] = {"dwDirectXVersionMajor", "dwDirectXVersionMinor", "szDirectXVersionLetter"};
    uint32_t index = A32(1);
    if (index >= sizeof names / sizeof *names) {
        RET(INVALID_ARGUMENT, 4);
    }
    size_t length = strlen(names[index]) + 1;
    if (A32(3) < length || !cnc_guest_readwrite(A32(2), 2 * length)) {
        RET(INVALID_ARGUMENT, 4);
    }
    uint16_t *out = hle_ptr(A32(2));
    for (size_t i = 0; i < length; i++) {
        out[i] = names[index][i];
    }
    RET(0, 4);
}

static void get_property(void) {
    if (!cnc_guest_readwrite(A32(2), 16)) {
        RET(POINTER_ERROR, 3);
    }
    uint32_t variant[] = {19, 0, 0, 0};
    if (name_matches(A32(1), "dwDirectXVersionMajor")) {
        variant[2] = 9;
    } else if (name_matches(A32(1), "szDirectXVersionLetter")) {
        static const uint16_t version[] = {'c', 0};
        uint32_t mark = hle_scratch_mark();
        uint32_t address = hle_scratch_copy(version, sizeof version);
        variant[0] = 8; /* VT_BSTR */
        variant[2] = hle_call_guest(hle_resolve("SysAllocString"), 1, &address);
        hle_scratch_release(mark);
        if (!variant[2]) {
            RET(OUT_OF_MEMORY, 3);
        }
    } else if (!name_matches(A32(1), "dwDirectXVersionMinor")) {
        RET(INVALID_ARGUMENT, 3);
    }
    memcpy(hle_ptr(A32(2)), variant, sizeof variant);
    RET(0, 3);
}

static uint32_t make_provider(const uint8_t *iid, uint32_t *out) {
    if (memcmp(iid, provider_iid, sizeof provider_iid) &&
        memcmp(iid, unknown_iid, sizeof unknown_iid)) {
        return NO_INTERFACE;
    }
    *out = hle_com_new(provider_vtable, 8);
    return *out ? 0 : OUT_OF_MEMORY;
}

void cnc_vancouver_register_dxdiag(void) {
    static const uint8_t clsid[] = {
        0x71,0x80,0x5b,0xa6,0xfe,0x3b,0x13,0x42,0x9a,0x5b,0x49,0x1d,0xa4,0x46,0x1c,0xa7
    };
    static const win32hle_shim provider[] = {
        {"IDxDiagProvider::QueryInterface", hle_com_QueryInterface},
        {"IDxDiagProvider::AddRef", hle_com_AddRef},
        {"IDxDiagProvider::Release", hle_com_Release},
        {"IDxDiagProvider::Initialize", initialize},
        {"IDxDiagProvider::GetRootContainer", get_root},
        {NULL, NULL},
    };
    static const win32hle_shim container[] = {
        {"IDxDiagContainer::QueryInterface", hle_com_QueryInterface},
        {"IDxDiagContainer::AddRef", hle_com_AddRef},
        {"IDxDiagContainer::Release", hle_com_Release},
        {"IDxDiagContainer::GetNumberOfChildContainers", child_count},
        {"IDxDiagContainer::EnumChildContainerNames", enum_child},
        {"IDxDiagContainer::GetChildContainer", get_child},
        {"IDxDiagContainer::GetNumberOfProps", property_count},
        {"IDxDiagContainer::EnumPropNames", enum_property},
        {"IDxDiagContainer::GetProp", get_property},
        {NULL, NULL},
    };
    provider_vtable = hle_com_vtable(provider);
    container_vtable = hle_com_vtable(container);
    hle_com_register_class(clsid, make_provider);
}
