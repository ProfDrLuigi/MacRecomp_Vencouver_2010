#include "win32hle.h"

#include <CoreFoundation/CoreFoundation.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <net/if_dl.h>
#include <netinet/in.h>
#include <pthread.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* XSocket exports use the same PE32 call frames as these WinSock calls. */
uint32_t cnc_vancouver_resolve(const char *name) {
    static const struct { unsigned ordinal; const char *target; } socket_imports[] = {
        {1, "WSAStartup"}, {2, "WSACleanup"},
        {4, "closesocket"}, {5, "shutdown"}, {6, "ioctlsocket"},
        {7, "setsockopt"}, {8, "getsockopt"}, {9, "getsockname"},
        {10, "getpeername"}, {11, "bind"}, {12, "connect"},
        {13, "listen"}, {14, "accept"}, {15, "select"},
        {18, "recv"}, {20, "recvfrom"}, {22, "send"}, {24, "sendto"},
        {26, "inet_addr"}, {27, "WSAGetLastError"}, {28, "WSASetLastError"},
        {37, "htonl"}, {38, "ntohs"}, {39, "ntohl"}, {40, "htons"},
    };
    if (!strcasecmp(name, "kernel32.dll!IsProcessorFeaturePresent")) {
        return hle_resolve("kernel32.dll!IsProcessorFeaturePresent");
    }
    if (!strcasecmp(name, "d3dx9_38.dll!D3DXCreateBuffer") ||
        !strcasecmp(name, "shlwapi.dll!PathAppendW") ||
        !strcasecmp(name, "kernel32.dll!GetUserDefaultUILanguage") ||
        !strcasecmp(name, "advapi32.dll!RegCreateKeyW") ||
        !strcasecmp(name, "advapi32.dll!RegSetValueExW")) {
        return hle_resolve(name);
    }
    if (strncasecmp(name, "xlive.dll#", 10)) {
        return 0;
    }
    for (size_t i = 0; i < sizeof socket_imports / sizeof *socket_imports; i++) {
        char ordinal[12];
        snprintf(ordinal, sizeof ordinal, "%u", socket_imports[i].ordinal);
        if (!strcmp(name + 10, ordinal)) {
            return hle_resolve(socket_imports[i].target);
        }
    }
    return hle_resolve(name);
}

extern int cnc_guest_readable(uint32_t, uint64_t);
extern int cnc_guest_readwrite(uint32_t, uint64_t);
extern int cnc_vancouver_voice_available(void);

static void net_socket(void) {
    recomp_func_t open_socket = recomp_lookup_import(hle_resolve("socket"));
    /* XSocket's system-link datagrams use VDP (254). The native LAN
     * transport carries the title's datagrams over ordinary UDP. */
    if (A32(0) == 2 && A32(1) == 2 && A32(2) == 254) {
        MEM32(g_esp + 12) = IPPROTO_UDP;
    }
    open_socket();
}

static int live_initialized;
enum { LIVE_NOTIFY_SYSTEM = 1, LIVE_NOTIFY_SIGNIN_CHANGED = 10 };
static uint32_t live_pending_signin[16];


static void live_initialize(void) {
    uint32_t initialization = A32(0), size;
    if (!cnc_guest_readable(initialization, sizeof size)) {
        RET(0x80070057u, 2);
    }
    memcpy(&size, hle_ptr(initialization), sizeof size);
    if (size != 28 || !cnc_guest_readable(initialization, size)) {
        RET(0x80070057u, 2);
    }
    live_initialized = 1;
    RET(0, 2);
}

static void live_uninitialize(void) {
    live_initialized = 0;
    memset(live_pending_signin, 0, sizeof live_pending_signin);
    RET(0, 0);
}

static void live_pretranslate_message(void) {
    // The local provider has no overlay to consume the window message.
    RET(0, 1);
}

static void live_show_guide(void) {
    // The macOS build has no Games for Windows LIVE overlay.
    RET(50, 1); // ERROR_NOT_SUPPORTED
}

static void live_render(void) {
    RET(live_initialized ? 0 : 0x800401f0u, 0);
}

static void live_notify_create(void) {
    if (!live_initialized) {
        RET(0, 2);
    }
    const int system = (A32(0) & LIVE_NOTIFY_SYSTEM) != 0;
    uint32_t *pending = NULL;
    if(system){
        for(unsigned i=0;i<sizeof live_pending_signin/sizeof *live_pending_signin;i++){
            if(!live_pending_signin[i]){
                pending=&live_pending_signin[i];
                break;
            }
        }
        if(!pending)RET(0,2);
    }
    uint32_t args[] = {0, 1, system, 0};
    uint32_t event=hle_call_guest(hle_resolve("CreateEventA"), 4, args);
    if(pending)*pending=event;
    RET(event, 2);
}

static void live_notify_next(void) {
    uint32_t handle=A32(0), filter=A32(1), id=A32(2), parameter=A32(3);
    if(!handle||(filter&&filter!=LIVE_NOTIFY_SIGNIN_CHANGED)||
       !cnc_guest_readwrite(id,4)||!cnc_guest_readwrite(parameter,4))RET(0,4);
    for(unsigned i=0;i<sizeof live_pending_signin/sizeof *live_pending_signin;i++){
        if(live_pending_signin[i]!=handle)continue;
        live_pending_signin[i]=0;
        hle_call_guest(hle_resolve("ResetEvent"),1,&handle);
        MEM32(id)=LIVE_NOTIFY_SIGNIN_CHANGED;
        MEM32(parameter)=1; /* User index zero changed. */
        RET(1,4);
    }
    RET(0,4);
}

static void live_close(void) {
    uint32_t handle = A32(0);
    for(unsigned i=0;i<sizeof live_pending_signin/sizeof *live_pending_signin;i++)
        if(live_pending_signin[i]==handle)live_pending_signin[i]=0;
    RET(hle_call_guest(hle_resolve("CloseHandle"), 1, &handle), 1);
}

typedef struct {
    struct in_addr address, online_address;
    uint16_t online_port;
    uint8_t ethernet[6], online_token[20];
} VancouverNetworkAddress;

_Static_assert(sizeof(VancouverNetworkAddress) == 36, "PE32 XNADDR layout");

typedef struct {
    VancouverNetworkAddress address;
    uint8_t session[8];
    int connected;
} VancouverPeer;

enum { NET_BAD_ADDRESS = 10014, NET_UNKNOWN_PEER = 10038, NET_NO_SPACE = 10055 };

static pthread_mutex_t net_lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned net_users;
static int net_active_key = -1;
static VancouverPeer net_peers[32];
static struct {
    uint8_t id[8], key[16];
    int registered;
} link_keys[32];

static void net_startup(void) {
    uint32_t parameters = A32(0);
    if (parameters && !cnc_guest_readable(parameters, 1)) {
        RET(NET_BAD_ADDRESS, 1);
    }
    pthread_mutex_lock(&net_lock);
    net_users++;
    pthread_mutex_unlock(&net_lock);
    RET(0, 1);
}

static void net_cleanup(void) {
    pthread_mutex_lock(&net_lock);
    if (!net_users) {
        pthread_mutex_unlock(&net_lock);
        RET(10093, 0); /* WSANOTINITIALISED */
    }
    if (!--net_users) {
        memset(net_peers, 0, sizeof net_peers);
        net_active_key = -1;
        memset(link_keys, 0, sizeof link_keys);
    }
    pthread_mutex_unlock(&net_lock);
    RET(0, 0);
}

static void net_random(void) {
    if (A32(1) && !cnc_guest_readwrite(A32(0), A32(1))) {
        RET(10014, 2);
    }
    if (A32(1)) {
        arc4random_buf(hle_ptr(A32(0)), A32(1));
    }
    RET(0, 2);
}

static void net_create_key(void) {
    uint32_t identifier = A32(0), key = A32(1);
    if (!cnc_guest_readwrite(identifier, 8) || !cnc_guest_readwrite(key, 16)) {
        RET(10014, 2);
    }
    arc4random_buf(hle_ptr(identifier), 8);
    arc4random_buf(hle_ptr(key), 16);
    *(uint8_t *)hle_ptr(identifier) &= 0x1f; /* System-link session identifier. */
    RET(0, 2);
}

static void net_register_key(void) {
    if (!cnc_guest_readable(A32(0), 8) || !cnc_guest_readable(A32(1), 16)) {
        RET(NET_BAD_ADDRESS, 2);
    }
    int available = -1;
    pthread_mutex_lock(&net_lock);
    for (size_t i = 0; i < sizeof link_keys / sizeof *link_keys; i++) {
        if (link_keys[i].registered && !memcmp(link_keys[i].id, hle_ptr(A32(0)), 8)) {
            pthread_mutex_unlock(&net_lock);
            RET(10037, 2);
        }
        if (!link_keys[i].registered && available < 0) {
            available = (int)i;
        }
    }
    if (available < 0) {
        pthread_mutex_unlock(&net_lock);
        RET(NET_NO_SPACE, 2);
    }
    memcpy(link_keys[available].id, hle_ptr(A32(0)), 8);
    memcpy(link_keys[available].key, hle_ptr(A32(1)), 16);
    link_keys[available].registered = 1;
    net_active_key = available;
    pthread_mutex_unlock(&net_lock);
    RET(0, 2);
}

static void net_unregister_key(void) {
    if (!cnc_guest_readable(A32(0), 8)) {
        RET(NET_BAD_ADDRESS, 1);
    }
    const void *session = hle_ptr(A32(0));
    int removed = 0;
    pthread_mutex_lock(&net_lock);
    for (size_t i = 0; i < sizeof link_keys / sizeof *link_keys; i++) {
        if (link_keys[i].registered && !memcmp(link_keys[i].id, session, 8)) {
            memset(&link_keys[i], 0, sizeof link_keys[i]);
            if (net_active_key == (int)i) net_active_key = -1;
            removed = 1;
            break;
        }
    }
    for (size_t i = 0; i < sizeof net_peers / sizeof *net_peers; i++) {
        if (net_peers[i].address.address.s_addr && !memcmp(net_peers[i].session, session, 8)) {
            memset(&net_peers[i], 0, sizeof net_peers[i]);
        }
    }
    pthread_mutex_unlock(&net_lock);
    RET(removed ? 0 : 10022, 1);
}

/* The local transport uses IPv4 directly in place of XNet's virtual secure
 * addresses. Retain the title's address and session ID for its reverse lookup. */
static VancouverPeer *net_find_peer(uint32_t address) {
    for (size_t i = 0; i < sizeof net_peers / sizeof *net_peers; i++) {
        if (net_peers[i].address.address.s_addr == address) return &net_peers[i];
    }
    return NULL;
}

static void net_xnaddr_to_inaddr(void) {
    VancouverNetworkAddress address;
    if (!cnc_guest_readable(A32(0), sizeof address) || !cnc_guest_readable(A32(1), 8) ||
        !cnc_guest_readwrite(A32(2), sizeof address.address)) {
        RET(NET_BAD_ADDRESS, 3);
    }
    memcpy(&address, hle_ptr(A32(0)), sizeof address);
    const uint32_t ipv4 = address.address.s_addr;
    if (!ipv4 || ipv4 == INADDR_BROADCAST || IN_MULTICAST(ntohl(ipv4))) {
        RET(NET_UNKNOWN_PEER, 3);
    }
    pthread_mutex_lock(&net_lock);
    VancouverPeer *peer = net_find_peer(ipv4);
    if (!peer) peer = net_find_peer(0);
    if (!peer) {
        pthread_mutex_unlock(&net_lock);
        RET(NET_NO_SPACE, 3);
    }
    const void *session = hle_ptr(A32(1));
    if (memcmp(peer->session, session, sizeof peer->session)) peer->connected = 0;
    peer->address = address;
    memcpy(peer->session, session, sizeof peer->session);
    pthread_mutex_unlock(&net_lock);
    MEM32(A32(2)) = ipv4;
    RET(0, 3);
}

static void net_inaddr_to_xnaddr(void) {
    if ((A32(1) && !cnc_guest_readwrite(A32(1), sizeof(VancouverNetworkAddress))) ||
        (A32(2) && !cnc_guest_readwrite(A32(2), 8))) {
        RET(NET_BAD_ADDRESS, 3);
    }
    if (!A32(0)) RET(NET_UNKNOWN_PEER, 3);
    pthread_mutex_lock(&net_lock);
    const uint32_t ipv4 = A32(0);
    VancouverPeer *peer = net_find_peer(ipv4);
    if (!peer && net_active_key >= 0 && ipv4 != INADDR_BROADCAST &&
        !IN_MULTICAST(ntohl(ipv4))) {
        /* On the accepting side the first game datagram supplies the peer
         * address. The host already has the LAN session key registered. */
        peer = net_find_peer(0);
        if (peer) {
            peer->address.address.s_addr = ipv4;
            peer->address.ethernet[0] = 2; /* Locally administered identifier. */
            memcpy(peer->address.ethernet + 2, &ipv4, sizeof ipv4);
            memcpy(peer->session, link_keys[net_active_key].id, sizeof peer->session);
            peer->connected = 1;
        }
    }
    if (peer) {
        if (A32(1)) memcpy(hle_ptr(A32(1)), &peer->address, sizeof peer->address);
        if (A32(2)) memcpy(hle_ptr(A32(2)), peer->session, sizeof peer->session);
    }
    pthread_mutex_unlock(&net_lock);
    RET(peer ? 0 : NET_UNKNOWN_PEER, 3);
}

static void net_unregister_inaddr(void) {
    pthread_mutex_lock(&net_lock);
    VancouverPeer *peer = A32(0) ? net_find_peer(A32(0)) : NULL;
    if (peer) memset(peer, 0, sizeof *peer);
    pthread_mutex_unlock(&net_lock);
    RET(peer ? 0 : NET_UNKNOWN_PEER, 1);
}

static void net_connect(void) {
    pthread_mutex_lock(&net_lock);
    VancouverPeer *peer = A32(0) ? net_find_peer(A32(0)) : NULL;
    if (peer) peer->connected = 1;
    pthread_mutex_unlock(&net_lock);
    RET(peer ? 0 : NET_UNKNOWN_PEER, 1);
}

int cnc_vancouver_has_connected_peer(void) {
    pthread_mutex_lock(&net_lock);
    int connected = 0;
    for (size_t i = 0; i < sizeof net_peers / sizeof *net_peers; i++) {
        if (net_peers[i].connected) {
            connected = 1;
            break;
        }
    }
    pthread_mutex_unlock(&net_lock);
    return connected;
}

static void net_connect_status(void) {
    pthread_mutex_lock(&net_lock);
    const VancouverPeer *peer = A32(0) ? net_find_peer(A32(0)) : NULL;
    const unsigned status = peer ? (peer->connected ? 2 : 0) : 3;
    pthread_mutex_unlock(&net_lock);
    RET(status, 1);
}

static int local_online_initialized;

static void online_startup(void) {
    local_online_initialized = live_initialized;
    RET(local_online_initialized ? 0 : 0x800401f0u, 0);
}

static void online_cleanup(void) {
    local_online_initialized = 0;
    RET(0, 0);
}

static void presence_initialize(void) {
    /* No friends are subscribed in the local session. */
    RET(local_online_initialized ? 0 : 0x800401f0u, 1);
}

static int net_lan_address(VancouverNetworkAddress *address) {
    struct ifaddrs *interfaces = NULL;
    if (getifaddrs(&interfaces)) return 0;
    int found = 0;
    for (const struct ifaddrs *it = interfaces; it; it = it->ifa_next) {
        const unsigned flags = it->ifa_flags;
        const unsigned required = IFF_UP | IFF_RUNNING | IFF_BROADCAST;
        if (!it->ifa_addr || it->ifa_addr->sa_family != AF_INET ||
            (flags & required) != required || (flags & IFF_LOOPBACK)) continue;
        const struct sockaddr_in *ipv4 = (const struct sockaddr_in *)it->ifa_addr;
        if (!ipv4->sin_addr.s_addr) continue;
        for (const struct ifaddrs *link = interfaces; link; link = link->ifa_next) {
            if (!link->ifa_addr || link->ifa_addr->sa_family != AF_LINK ||
                strcmp(it->ifa_name, link->ifa_name)) continue;
            const struct sockaddr_dl *ethernet = (const struct sockaddr_dl *)link->ifa_addr;
            if (ethernet->sdl_alen != sizeof address->ethernet) continue;
            const size_t offset = offsetof(struct sockaddr_dl, sdl_data) + ethernet->sdl_nlen;
            if (offset + sizeof address->ethernet > ethernet->sdl_len) continue;
            address->address = ipv4->sin_addr;
            memcpy(address->ethernet, LLADDR(ethernet), sizeof address->ethernet);
            found = 1;
            break;
        }
        if (found) break;
    }
    freeifaddrs(interfaces);
    return found;
}

static void net_title_address(void) {
    VancouverNetworkAddress address = {0};
    pthread_mutex_lock(&net_lock);
    int started = net_users != 0;
    pthread_mutex_unlock(&net_lock);
    int found = started && net_lan_address(&address);
    if (!cnc_guest_readwrite(A32(0), sizeof address)) RET(1, 1);
    memcpy(hle_ptr(A32(0)), &address, sizeof address);
    RET(found ? 0x06 : 0x01, 1); /* Ethernet with IPv4, or no address. */
}

static void net_broadcast_status(void) {
    RET(0, 1);
}

static uint16_t system_link_port;

static void net_set_system_link_port(void) {
    system_link_port = (uint16_t)A32(0);
    RET(0, 1);
}

static void net_get_system_link_port(void) {
    if (!cnc_guest_readwrite(A32(0), sizeof system_link_port)) RET(10014, 1);
    MEM16(A32(0)) = system_link_port;
    RET(0, 1);
}

static void net_link_status(void) {
    VancouverNetworkAddress address = {0};
    RET(net_lan_address(&address) ? 1 : 0, 0);
}

/* A stable offline profile lets the game use its own save system. */
static const uint64_t local_xuid = UINT64_C(0xe00000005345082c);
static pthread_once_t lan_identity_once = PTHREAD_ONCE_INIT;
static uint64_t lan_xuid;

static void initialize_lan_identity(void) {
    arc4random_buf(&lan_xuid, sizeof lan_xuid);
    lan_xuid = (lan_xuid & UINT64_C(0x0000ffffffffffff)) | UINT64_C(0xe001000000000000);
}

static uint64_t live_lan_xuid(void) {
    pthread_once(&lan_identity_once, initialize_lan_identity);
    return lan_xuid;
}

static void live_copy_user_name(char name[16]) {
    const char *setting = getenv("PCNATIVE_VANCOUVER_PLAYER_NAME");
    if (setting && *setting) {
        CFStringRef text = CFStringCreateWithCString(NULL, setting, kCFStringEncodingUTF8);
        if (text) {
            char encoded[16] = {0};
            int valid = CFStringGetCString(text, encoded, sizeof encoded, kCFStringEncodingWindowsLatin1);
            CFRelease(text);
            if (valid) {
                for (const unsigned char *p = (const unsigned char *)encoded; *p; p++) {
                    if (*p < 0x20 || *p == 0x7f) valid = 0;
                }
                if (valid) {
                    memcpy(name, encoded, sizeof encoded);
                    return;
                }
            }
        }
    }
    memcpy(name, "Player", sizeof "Player");
}

enum { LIVE_LOCAL_SIGNIN = 1, LIVE_NO_SUCH_USER = 1317, LIVE_INVALID_PARAMETER = 87 };

static int live_has_user(uint32_t index) {
    return live_initialized && index == 0;
}

static void live_set_context(void) {
    RET(live_has_user(A32(0)) ? 0 : LIVE_NO_SUCH_USER, 3);
}

static void live_signin_state(void) {
    RET(live_has_user(A32(0)) ? LIVE_LOCAL_SIGNIN : 0, 1);
}

static void live_user_xuid(void) {
    if (!live_has_user(A32(0))) RET(LIVE_NO_SUCH_USER, 2);
    if (!cnc_guest_readwrite(A32(1), sizeof local_xuid)) RET(LIVE_INVALID_PARAMETER, 2);
    /* The pinned executable only calls XUserGetXUID from its voice manager. */
    const uint64_t xuid = live_lan_xuid();
    memcpy(hle_ptr(A32(1)), &xuid, sizeof xuid);
    RET(0, 2);
}

static void live_check_privilege(void) {
    if (!live_has_user(A32(0))) RET(LIVE_NO_SUCH_USER, 3);
    if (!cnc_guest_readwrite(A32(2), sizeof(uint32_t))) RET(LIVE_INVALID_PARAMETER, 3);
    MEM32(A32(2)) = A32(1) == 252 && cnc_vancouver_voice_available();
    RET(0, 3);
}

static void live_query_mute_list(void) {
    if (!live_has_user(A32(0))) RET(LIVE_NO_SUCH_USER, 4);
    if (!cnc_guest_readwrite(A32(3), sizeof(uint32_t))) RET(LIVE_INVALID_PARAMETER, 4);
    MEM32(A32(3)) = 0; /* LAN players use the game's in-session mute state. */
    RET(0, 4);
}

static void live_signin_info(void) {
    const uint32_t flags = A32(1), out = A32(2);
    struct {
        uint64_t xuid;
        uint32_t flags, state, guest_number, sponsor;
        char name[16];
    } info = { .state = LIVE_LOCAL_SIGNIN };
    _Static_assert(sizeof info == 40, "XUSER_SIGNIN_INFO PE32 layout");
    if (flags & ~3u || flags == 3) RET(LIVE_INVALID_PARAMETER, 3);
    if (!live_has_user(A32(0)) || (flags & 2)) RET(LIVE_NO_SUCH_USER, 3);
    if (!cnc_guest_readwrite(out, sizeof info)) RET(LIVE_INVALID_PARAMETER, 3);
    /* The game reads the LAN player roster ID through this sign-in call.
     * The regular profile lookup keeps the ID used by existing saves. */
    info.xuid = MEM32(g_esp) == 0x005e9b11 && cnc_vancouver_voice_available()
        ? live_lan_xuid() : local_xuid;
    live_copy_user_name(info.name);
    memcpy(hle_ptr(out), &info, sizeof info);
    RET(0, 3);
}

static void live_device_create(void) {
    RET(live_initialized ? 0 : 0x800401f0u, 2);
}

static void live_device_reset(void) {
    RET(live_initialized ? 0 : 0x800401f0u, 1);
}

static void user_ui_language(void) {
    const char *language = getenv("PCNATIVE_VANCOUVER_LANGUAGE");
    static const struct { const char *name; uint16_t lcid; } supported[] = {
        {"de", 0x0407}, {"en", 0x0409}, {"fr", 0x040c}, {"it", 0x0410}, {"es", 0x0c0a},
    };
    for (size_t i = 0; language && i < sizeof supported / sizeof *supported; i++) {
        if (!strcmp(language, supported[i].name)) {
            RET(supported[i].lcid, 0);
        }
    }
    RET(0x0409, 0);
}

void cnc_vancouver_copy(uint32_t destination, uint32_t source, uint32_t size) {
    if (!size) {
        return;
    }
    if (!cnc_guest_readable(source, size) || !cnc_guest_readwrite(destination, size)) {
        hle_fatal("Vancouver: byte copy outside guest memory");
    }
    memmove(hle_ptr(destination), hle_ptr(source), size);
}

static void sys_string_len(void) {
    uint32_t address = A32(0), bytes = 0;
    if (address >= 4 && cnc_guest_readable(address - 4, sizeof bytes)) {
        memcpy(&bytes, hle_ptr(address - 4), sizeof bytes);
    }
    RET(bytes / 2, 1);
}

enum { BUFFER_LENGTH = 8, BUFFER_PAYLOAD = 16 };
static uint32_t buffer_vtable;

static int copy_path_w(uint32_t address, uint16_t *path) {
    if (!address || address > UINT32_MAX - 520) {
        return -1;
    }
    for (int i = 0; i < 260; i++) {
        uint32_t cell = address + (uint32_t)i * 2;
        if (!cnc_guest_readable(cell, sizeof(*path))) {
            return -1;
        }
        memcpy(path + i, hle_ptr(cell), sizeof(*path));
        if (!path[i]) {
            return i;
        }
    }
    return -1;
}

static void path_append_w(void) {
    uint32_t out = A32(0);
    uint16_t base[260], suffix[260];
    int base_size = copy_path_w(out, base);
    int suffix_size = copy_path_w(A32(1), suffix);
    if (base_size < 0 || suffix_size < 0 || !cnc_guest_readwrite(out, sizeof base)) {
        RET(0, 2);
    }
    int start = 0;
    while (start < suffix_size && (suffix[start] == 92 || suffix[start] == '/')) {
        start++;
    }
    if (suffix_size - start >= 2 && suffix[start + 1] == ':') {
        base_size = 0;
    }
    int separator = base_size && suffix_size > start &&
                    base[base_size - 1] != 92 && base[base_size - 1] != '/';
    if (base_size + separator + suffix_size - start >= 260) {
        memset(hle_ptr(out), 0, sizeof(uint16_t));
        RET(0, 2);
    }
    if (separator) {
        base[base_size++] = 92;
    }
    memcpy(base + base_size, suffix + start, (size_t)(suffix_size - start + 1) * sizeof(uint16_t));
    memcpy(hle_ptr(out), base, (size_t)(base_size + suffix_size - start + 1) * sizeof(uint16_t));
    RET(1, 2);
}

static uint32_t utf8_registry_string(const uint16_t *value, CFIndex count, uint32_t *length) {
    CFStringRef string = CFStringCreateWithCharacters(NULL, value, count);
    if (!string) {
        return 0;
    }
    CFIndex capacity = CFStringGetMaximumSizeForEncoding(count, kCFStringEncodingUTF8) + 1;
    uint32_t address = hle_scratch((uint32_t)capacity);
    CFIndex written = 0;
    CFIndex converted = CFStringGetBytes(string, CFRangeMake(0, count), kCFStringEncodingUTF8, 0,
                                          false, hle_ptr(address), capacity - 1, &written);
    CFRelease(string);
    if (converted != count) {
        return 0;
    }
    ((char *)hle_ptr(address))[written] = '\0';
    *length = (uint32_t)written;
    return address;
}

static void reg_create_key_w(void) {
    uint16_t key[260];
    int count = copy_path_w(A32(1), key);
    if (count < 0 || !cnc_guest_readwrite(A32(2), sizeof(uint32_t))) {
        RET(87, 3);
    }
    uint32_t mark = hle_scratch_mark(), length;
    uint32_t name = utf8_registry_string(key, count, &length);
    uint32_t args[] = {A32(0), name, A32(2)};
    uint32_t result = name ? hle_call_guest(hle_resolve("RegCreateKeyA"), 3, args) : 1113;
    hle_scratch_release(mark);
    RET(result, 3);
}

static void reg_set_value_ex_w(void) {
    uint16_t key[260];
    int count = A32(1) ? copy_path_w(A32(1), key) : 0;
    uint32_t type = A32(3), data = A32(4), size = A32(5);
    if (count < 0 || (size && !cnc_guest_readable(data, size))) {
        RET(87, 6);
    }
    uint32_t mark = hle_scratch_mark(), length;
    uint32_t name = utf8_registry_string(key, count, &length);
    uint32_t result = 1113;
    if (type == 1 || type == 2 || type == 7) {
        if (size % 2 || size > 65536) {
            hle_scratch_release(mark);
            RET(87, 6);
        }
        data = utf8_registry_string(hle_ptr(data), size / 2, &size);
        if (!data) {
            hle_scratch_release(mark);
            RET(result, 6);
        }
    }
    if (name) {
        uint32_t args[] = {A32(0), name, 0, type, data, size};
        result = hle_call_guest(hle_resolve("RegSetValueExA"), 6, args);
    }
    hle_scratch_release(mark);
    RET(result, 6);
}

static void buffer_pointer(void) {
    uint32_t object = A32(0);
    RET(cnc_guest_readable(object, BUFFER_PAYLOAD) ? object + BUFFER_PAYLOAD : 0, 1);
}

static void buffer_size(void) {
    uint32_t object = A32(0);
    uint32_t length = 0;
    if (cnc_guest_readable(object, BUFFER_PAYLOAD)) {
        memcpy(&length, hle_ptr(object + BUFFER_LENGTH), sizeof length);
    }
    RET(length, 1);
}

static void buffer_create(void) {
    uint32_t size = A32(0);
    uint32_t out = A32(1);
    if (!cnc_guest_readwrite(out, sizeof(uint32_t))) {
        RET(0x80004003u, 2);
    }
    uint32_t object = 0;
    if (size <= UINT32_MAX - BUFFER_PAYLOAD) {
        object = hle_com_new(buffer_vtable, size + BUFFER_PAYLOAD);
    }
    memcpy(hle_ptr(out), &object, sizeof object);
    if (!object) {
        RET(0x8007000eu, 2);
    }
    memcpy(hle_ptr(object + BUFFER_LENGTH), &size, sizeof size);
    RET(0, 2);
}

uint32_t cnc_vancouver_audio_ring(uint32_t bytes) {
    // All six source voices retain pointers into this ring for their lifetime.
    static uint32_t address;
    if (!address) {
        void *storage = hle_heap_alloc(bytes, 1);
        if (!storage) hle_fatal("Vancouver: unable to allocate audio ring");
        memset(storage, 0, bytes);
        address = hle_va(storage);
    }
    return address;
}

uint32_t cnc_vancouver_launch_size(void) {
    const char *size = getenv("PCNATIVE_RTL_RENDER_SIZE");
    unsigned width, height;
    char extra;
    if (!size || sscanf(size, "%ux%u%c", &width, &height, &extra) != 2 ||
        width < 640 || height < 360 || width > 16384 || height > 16384) {
        return 0;
    }
    // Fit the engine's 16:9 canvas inside the launcher mode.
    if (width * 9 > height * 16) width = height * 16 / 9;
    height = (width * 9 + 8) / 16;
    fprintf(stderr, "[vancouver] Render resolution: %ux%u\n", width, height);
    return width | (height << 16);
}

double cnc_vancouver_frame_period(void) {
    const char *target = getenv("PCNATIVE_VANCOUVER_FPS");
    long fps = 60;
    if (target) {
        char *end;
        long rate = strtol(target, &end, 10);
        if (!*end && rate >= 25 && rate <= 120) {
            fps = rate;
        }
    }
    fprintf(stderr, "[vancouver] Frame-rate target: %ld FPS\n", fps);
    return 1.0 / (double)fps;
}

int cnc_vancouver_skip_intro(void) {
    const char *setting = getenv("PCNATIVE_VANCOUVER_SKIP_INTRO");
    return setting && !strcmp(setting, "1");
}

uint32_t cnc_vancouver_exp_import(void) {
    static uint32_t target;
    if (!target) {
        target = hle_resolve("msvcrt.dll!_CIexp");
    }
    return target;
}

static void processor_feature(void) {
    // PF_XMMI_INSTRUCTIONS_AVAILABLE describes the translated guest CPU.
    RET(A32(0) == 6, 1);
}

void cnc_vancouver_register(void) {
    extern void cnc_vancouver_register_dxdiag(void);
    static const win32hle_shim methods[] = {
        {"ID3DXBuffer::QueryInterface", hle_com_QueryInterface},
        {"ID3DXBuffer::AddRef", hle_com_AddRef},
        {"ID3DXBuffer::Release", hle_com_Release},
        {"ID3DXBuffer::GetBufferPointer", buffer_pointer},
        {"ID3DXBuffer::GetBufferSize", buffer_size},
        {NULL, NULL},
    };
    static const win32hle_shim imports[] = {
        {"d3dx9_38.dll!D3DXCreateBuffer", buffer_create},
        {"shlwapi.dll!PathAppendW", path_append_w},
        {"advapi32.dll!RegCreateKeyW", reg_create_key_w},
        {"advapi32.dll!RegSetValueExW", reg_set_value_ex_w},
        {"oleaut32.dll#7", sys_string_len},
        {"kernel32.dll!GetUserDefaultUILanguage", user_ui_language},
        {"kernel32.dll!IsProcessorFeaturePresent", processor_feature},
        {"xlive.dll#5297", live_initialize},
        {"xlive.dll#5003", live_uninitialize},
        {"xlive.dll#5002", live_render},
        {"xlive.dll#5215", live_show_guide},
        {"xlive.dll#5030", live_pretranslate_message},
        {"xlive.dll#5270", live_notify_create},
        {"xlive.dll#651", live_notify_next},
        {"xlive.dll#5251", live_close},
        {"xlive.dll#3", net_socket},
        {"xlive.dll#51", net_startup},
        {"xlive.dll#52", net_cleanup},
        {"xlive.dll#53", net_random},
        {"xlive.dll#54", net_create_key},
        {"xlive.dll#55", net_register_key},
        {"xlive.dll#56", net_unregister_key},
        {"xlive.dll#57", net_xnaddr_to_inaddr},
        {"xlive.dll#60", net_inaddr_to_xnaddr},
        {"xlive.dll#63", net_unregister_inaddr},
        {"xlive.dll#65", net_connect},
        {"xlive.dll#66", net_connect_status},
        {"xlive.dll#73", net_title_address},
        {"xlive.dll#76", net_broadcast_status},
        {"xlive.dll#75", net_link_status},
        {"xlive.dll#83", net_get_system_link_port},
        {"xlive.dll#84", net_set_system_link_port},
        {"xlive.dll#5310", online_startup},
        {"xlive.dll#5311", online_cleanup},
        {"xlive.dll#5313", presence_initialize},
        {"xlive.dll#5314", live_query_mute_list},
        {"xlive.dll#5261", live_user_xuid},
        {"xlive.dll#5262", live_signin_state},
        {"xlive.dll#5265", live_check_privilege},
        {"xlive.dll#5267", live_signin_info},
        {"xlive.dll#5277", live_set_context},
        {"xlive.dll#5005", live_device_create},
        {"xlive.dll#5007", live_device_reset},
        {NULL, NULL},
    };
    buffer_vtable = hle_com_vtable(methods);
    win32hle_register(imports);
    cnc_vancouver_register_dxdiag();
    extern void cnc_vancouver_register_voice(void);
    cnc_vancouver_register_voice();
}
