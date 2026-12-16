#include <SDL.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void update_test_controller(void) {
    static SDL_Joystick *virtual_pad;
    static int attempted;
    static char last[32];
    const char *path = getenv("VANCOUVER_TEST_PAD");
    if (path && !attempted) {
        attempted = 1;
        SDL_VirtualJoystickDesc description = {
            .version = SDL_VIRTUAL_JOYSTICK_DESC_VERSION,
            .type = SDL_JOYSTICK_TYPE_GAMECONTROLLER,
            .naxes = SDL_CONTROLLER_AXIS_MAX,
            .nbuttons = SDL_CONTROLLER_BUTTON_MAX,
            .name = "Vancouver QA Controller",
        };
        int index = SDL_JoystickAttachVirtualEx(&description);
        if (index >= 0) virtual_pad = SDL_JoystickOpen(index);
        fprintf(stderr, "[vancouver-test] virtual controller %s: %s\n",
                virtual_pad ? "connected" : "failed", SDL_GetError());
    }
    if (path && virtual_pad) {
        char command[32] = "";
        FILE *input = fopen(path, "r");
        if (input) {
            if (fscanf(input, "%31s", command) != 1) command[0] = 0;
            fclose(input);
        }
        if (strcmp(last, command)) {
            for (int i = 0; i < SDL_CONTROLLER_BUTTON_MAX; i++) {
                const char *name = SDL_GameControllerGetStringForButton(i);
                SDL_JoystickSetVirtualButton(virtual_pad, i, name && !strcmp(command, name));
            }
            SDL_JoystickSetVirtualAxis(virtual_pad, SDL_CONTROLLER_AXIS_LEFTX,
                !strcmp(command, "left") ? -26000 : !strcmp(command, "right") ? 26000 : 0);
            SDL_JoystickSetVirtualAxis(virtual_pad, SDL_CONTROLLER_AXIS_LEFTY,
                !strcmp(command, "up") ? -26000 : !strcmp(command, "down") ? 26000 : 0);
            strcpy(last, command);
            fprintf(stderr, "[vancouver-test] button %s\n", *command ? command : "released");
        }
    }
    SDL_GameControllerUpdate();
}

__attribute__((used, section("__DATA,__interpose")))
static const struct { const void *replacement, *original; } interpose_update = {
    update_test_controller, SDL_GameControllerUpdate,
};
