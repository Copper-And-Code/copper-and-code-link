// SPDX-License-Identifier: MIT
// Every output of the companion's key translation, one line per input, for
// tests/test_keytext.py (the Python port in host/blehid/keytext.py must give the same).
#include <stdio.h>
#include "repl_input.h"
int main(void) {
    uint8_t out[REPL_KEY_BYTES];
    for(unsigned x=0;x<2;x++) for(unsigned layout=0;layout<2;layout++)
    for(unsigned caps=0;caps<2;caps++) for(unsigned num=0;num<2;num++)
    for(unsigned key=0;key<256;key++) for(unsigned mods=0;mods<256;mods++) {
        size_t n=repl_key_x((repl_layout_t)layout,(uint8_t)key,(uint8_t)mods,caps,num,x,out);
        if(!n) continue;
        printf("%u %u %u %u %u %u ",x,layout,caps,num,key,mods);
        for(size_t i=0;i<n;i++) printf("%02x",out[i]);
        putchar('\n');
    }
    return 0;
}
