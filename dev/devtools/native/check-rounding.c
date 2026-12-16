#include <assert.h>
#include <fenv.h>
#include <stdint.h>
#include <string.h>
#pragma STDC FENV_ACCESS ON

static float compute(float a, float b, int requested, int optimized) {
    const int old_round = fegetround();
    if (!optimized || old_round != requested) fesetround(requested);
    volatile float result = a + b;
    if (!optimized || old_round != requested) fesetround(old_round);
    return result;
}

int main(void) {
    int modes[] = { FE_TONEAREST, FE_DOWNWARD, FE_UPWARD, FE_TOWARDZERO };
    float values[] = { 1.0f, -1.0f, 0x1.000002p0f, -0x1.000002p0f };
    for (unsigned native = 0; native < 4; ++native) {
        for (unsigned guest = 0; guest < 4; ++guest) {
            for (unsigned input = 0; input < 4; ++input) {
                fesetround(modes[native]);
                feclearexcept(FE_ALL_EXCEPT);
                const float original = compute(values[input], 0x1p-24f, modes[guest], 0);
                const int exceptions = fetestexcept(FE_ALL_EXCEPT);
                assert(fegetround() == modes[native]);
                feclearexcept(FE_ALL_EXCEPT);
                const float optimized = compute(values[input], 0x1p-24f, modes[guest], 1);
                assert(memcmp(&original, &optimized, sizeof original) == 0);
                assert(fetestexcept(FE_ALL_EXCEPT) == exceptions);
                assert(fegetround() == modes[native]);
            }
        }
    }
}
