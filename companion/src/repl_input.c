// SPDX-License-Identifier: MIT
// The keyboard translation of bt-usb-gamepad-bridge (src/repl_input.c), an earlier project of the
// same author (MIT, not published); see repl_input.h for what was added.
#include "repl_input.h"
#include <stdio.h>
#include <string.h>

static size_t utf8(uint32_t c, uint8_t* out) {
    if(!c) return 0;
    if(c<128) { out[0]=(uint8_t)c; return 1; }
    if(c<2048) { out[0]=0xc0|(c>>6); out[1]=0x80|(c&63); return 2; }
    out[0]=0xe0|(c>>12); out[1]=0x80|((c>>6)&63); out[2]=0x80|(c&63); return 3;
}
static size_t sequence(uint8_t* out, const char* text) { size_t n=strlen(text); memcpy(out,text,n); return n; }

// ESC [ final, or ESC [ 1 ; m final with modifiers (m: the xterm parameter, 1 = none)
static size_t csi_letter(uint8_t* out, char final, unsigned m) {
    return m>1 ? (size_t)snprintf((char*)out,REPL_KEY_BYTES,"\x1b[1;%u%c",m,final)
               : (size_t)snprintf((char*)out,REPL_KEY_BYTES,"\x1b[%c",final);
}
// ESC [ n ~, or ESC [ n ; m ~
static size_t csi_tilde(uint8_t* out, unsigned n, unsigned m) {
    return m>1 ? (size_t)snprintf((char*)out,REPL_KEY_BYTES,"\x1b[%u;%u~",n,m)
               : (size_t)snprintf((char*)out,REPL_KEY_BYTES,"\x1b[%u~",n);
}
static size_t key_plain(repl_layout_t layout, uint8_t k, uint8_t mods, bool caps, bool num, uint8_t out[REPL_KEY_BYTES]);
size_t repl_key(repl_layout_t layout, uint8_t k, uint8_t mods, bool caps, bool num, uint8_t out[REPL_KEY_BYTES]) {
    return repl_key_x(layout,k,mods,caps,num,false,out);
}
size_t repl_key_x(repl_layout_t layout, uint8_t k, uint8_t mods, bool caps, bool num, bool xterm, uint8_t out[REPL_KEY_BYTES]) {
    if(!xterm) return key_plain(layout,k,mods,caps,num,out);
    bool sh=mods&0x22, ctrl=mods&0x11;
    bool altgr=layout==REPL_LAYOUT_IT && (mods&0x40 || ((mods&0x11)&&(mods&0x04)));
    bool alt=(mods&0x44) && !altgr;
    if(mods&0x88) return 0; // GUI: the host system's shortcuts, never text
    unsigned m=1+(sh?1:0)+(alt?2:0)+(ctrl?4:0);
    static const uint8_t fnum[]={15,17,18,19,20,21,23,24}; // F5..F12
    switch(k) {
        case 82: return csi_letter(out,'A',m);
        case 81: return csi_letter(out,'B',m);
        case 79: return csi_letter(out,'C',m);
        case 80: return csi_letter(out,'D',m);
        case 74: return csi_letter(out,'H',m);
        case 77: return csi_letter(out,'F',m);
        case 73: return csi_tilde(out,2,m);
        case 76: return csi_tilde(out,3,m);
        case 75: return csi_tilde(out,5,m);
        case 78: return csi_tilde(out,6,m);
        case 58: case 59: case 60: case 61:
            if(m>1) return csi_letter(out,(char)('P'+k-58),m);
            out[0]=27;out[1]='O';out[2]=(uint8_t)('P'+k-58);return 3;
        case 62: case 63: case 64: case 65: case 66: case 67: case 68: case 69:
            return csi_tilde(out,fnum[k-62],m);
        case 43: if(sh && !ctrl && !alt) {memcpy(out,"\x1b[Z",3);return 3;} break;
        default: break;
    }
    if(alt) {
        // Alt+key: ESC, then what the key gives without Alt (as an xterm with metaSendsEscape)
        uint8_t inner[REPL_KEY_BYTES];
        size_t n=key_plain(layout,k,(uint8_t)(mods&~0x44),caps,num,inner);
        if(!n || n+1>REPL_KEY_BYTES) return 0;
        out[0]=27;memcpy(out+1,inner,n);return n+1;
    }
    return key_plain(layout,k,mods,caps,num,out);
}
static size_t key_plain(repl_layout_t layout, uint8_t k, uint8_t mods, bool caps, bool num, uint8_t out[REPL_KEY_BYTES]) {
    bool sh=mods&0x22, ctrl=mods&0x11;
    bool altgr=layout==REPL_LAYOUT_IT && (mods&0x40 || ((mods&0x11)&&(mods&0x04)));
    // Alt/GUI shortcuts are not injected as text. IT RightAlt/Ctrl+Alt is AltGr.
    if(mods&0x88 || ((mods&0x44)&&!altgr)) return 0;
    uint32_t c=0;
    if(k>=4 && k<=29) {
        c='a'+k-4;
        if(altgr) { c=(k==8)?0x20ac:0; } // AltGr+E = euro
        else if(ctrl) { out[0]=(uint8_t)(k-3); return 1; }
        else if(sh!=caps) c-=32;
    } else if(k>=30 && k<=39) {
        static const char plain[]="1234567890";
        static const uint32_t us[]={ '!', '@', '#', '$', '%', '^', '&', '*', '(', ')' };
        static const uint32_t it[]={ '!', '"', 0xa3, '$', '%', '&', '/', '(', ')', '=' };
        if(altgr) {
            switch(k) { case 34:c=0x20ac;break; case 36:c='{';break; case 37:c='[';break;
                case 38:c=']';break; case 39:c='}';break; default:break; }
        } else c=sh?(layout==REPL_LAYOUT_IT?it[k-30]:us[k-30]):(uint32_t)plain[k-30];
    } else {
        // Enter is CR; Backspace is BS. Cursor sequences match MicroPython readline.
        switch(k) {
            case 40: case 88: out[0]='\r'; return 1;
            case 41: out[0]=27; return 1;
            case 42: out[0]=8; return 1;
            case 43: out[0]=9; return 1;
            case 44: c=' '; break;
            case 74: return sequence(out,"\x1b[H");
            case 75: return sequence(out,"\x1b[5~");
            case 78: return sequence(out,"\x1b[6~");
            case 77: return sequence(out,"\x1b[F");
            case 76: return sequence(out,"\x1b[3~");
            case 79: return sequence(out,"\x1b[C");
            case 80: return sequence(out,"\x1b[D");
            case 81: return sequence(out,"\x1b[B");
            case 82: return sequence(out,"\x1b[A");
            case 84: c='/';break; case 85:c='*';break; case 86:c='-';break; case 87:c='+';break;
            case 100:c=sh?'>':'<';break; // ISO extra key, if present
            default: break;
        }
        if(k>=89 && k<=99) {
            static const char keypad[]="1234567890.";
            if(num) c=keypad[k-89];
            else {
                switch(k) { case 90:return sequence(out,"\x1b[B"); case 92:return sequence(out,"\x1b[D");
                    case 94:return sequence(out,"\x1b[C"); case 96:return sequence(out,"\x1b[A");
                    case 95:return sequence(out,"\x1b[H"); case 89:return sequence(out,"\x1b[F");
                    case 99:return sequence(out,"\x1b[3~");
                    case 97:return sequence(out,"\x1b[5~");case 91:return sequence(out,"\x1b[6~");
                    default:break; }
            }
        }
        if(k>=45 && k<=56) {
            if(layout==REPL_LAYOUT_US) {
                switch(k) {
                    case 45:c=sh?'_':'-';break;case 46:c=sh?'+':'=';break;
                    case 47:c=sh?'{':'[';break;case 48:c=sh?'}':']';break;
                    case 49:case 50:c=sh?'|':'\\';break;
                    case 51:c=sh?':':';';break;case 52:c=sh?'"':'\'';break;
                    case 53:c=sh?'~':'`';break;case 54:c=sh?'<':',';break;
                    case 55:c=sh?'>':'.';break;case 56:c=sh?'?':'/';break;
                }
            } else if(altgr) {
                switch(k) {
                    case 45:c='`';break;case 46:c='~';break;
                    case 47:c=sh?'{':'[';break;case 48:c=sh?'}':']';break;
                    case 51:c='@';break;case 52:c='#';break;
                    case 54:c='<';break;case 55:c='>';break; // ANSI-keyboard fallback for ISO <> key
                    default:break;
                }
            } else {
                switch(k) {
                    case 45:c=sh?'?':'\'';break;case 46:c=sh?'^':0xec;break;
                    case 47:c=sh?0xe9:0xe8;break;case 48:c=sh?'*':'+';break;
                    case 49:case 50:c=sh?0xa7:0xf9;break;
                    case 51:c=sh?0xe7:0xf2;break;case 52:c=sh?0xb0:0xe0;break;
                    case 53:c=sh?'|':'\\';break;case 54:c=sh?';':',';break;
                    case 55:c=sh?':':'.';break;case 56:c=sh?'_':'-';break;
                }
                if(caps) {
                    switch(c) {case 0xec:c=0xcc;break;case 0xe9:c=0xc9;break;case 0xe8:c=0xc8;break;
                        case 0xf9:c=0xd9;break;case 0xe7:c=0xc7;break;case 0xf2:c=0xd2;break;case 0xe0:c=0xc0;break;}
                }
            }
        }
    }
    if(ctrl && !altgr) {
        // Standard terminal control codes, including Ctrl+Space/@ = NUL.
        if(c==' ' || c=='@' || c=='2') {out[0]=0;return 1;}
        if(c=='[') {out[0]=27;return 1;} if(c=='\\') {out[0]=28;return 1;}
        if(c==']') {out[0]=29;return 1;} if(c=='^'||c=='6') {out[0]=30;return 1;}
        if(c=='_'||c=='-') {out[0]=31;return 1;}
        if(c=='?'||c=='8') {out[0]=127;return 1;}
        return 0;
    }
    return utf8(c,out);
}

void repl_input_init(repl_input_t* s, repl_layout_t layout) { memset(s,0,sizeof(*s));s->layout=layout;s->num_lock=true; }
void repl_input_fault(repl_input_t* s) {
    s->armed=false;s->count=0;s->repeat_key=0;memset(s->previous,0,sizeof(s->previous));
}
static bool contains(const uint8_t* keys, uint8_t k) {
    for(unsigned i=0;i<REPL_KEYS_MAX;i++) if(keys[i]==k) return true;
    return false;
}
static bool neutral(const repl_report_t* r) {
    if(r->modifiers) return false;
    for(unsigned i=0;i<REPL_KEYS_MAX;i++) if(r->keys[i]) return false;
    return true;
}
static bool append(repl_input_t* s, const uint8_t* bytes, size_t n, uint32_t now) {
    if(n>REPL_QUEUE_BYTES-s->count) {repl_input_fault(s);return false;}
    if(n && !s->count) s->queued_at=now;
    memcpy(s->bytes+s->count,bytes,n);s->count+=n;return true;
}
static bool repeatable(uint8_t k, uint8_t mods) {
    return !(mods&0xdd) && ((k>=4&&k<=39)||k==42||k==44||(k>=45&&k<=56)||(k>=74&&k<=87)||(k>=89&&k<=100));
}
void repl_input_feed(repl_input_t* s, const repl_report_t* r, uint32_t now) {
    if((int32_t)(now-r->time_ms)>250) {repl_input_fault(s);return;}
    for(unsigned i=0;i<REPL_KEYS_MAX;i++) if(r->keys[i]>=1&&r->keys[i]<=3) {repl_input_fault(s);return;}
    s->modifiers=r->modifiers;
    if(!s->armed) {
        if(neutral(r)) {s->armed=true;memset(s->previous,0,sizeof(s->previous));}
        return;
    }
    if(s->repeat_key && !contains(r->keys,s->repeat_key)) s->repeat_key=0;
    for(unsigned i=0;i<REPL_KEYS_MAX;i++) {
        uint8_t k=r->keys[i];
        if(!k || contains(s->previous,k)) continue;
        bool duplicate=false;for(unsigned j=0;j<i;j++) duplicate |= r->keys[j]==k;
        if(duplicate) continue;
        if(k==57) {s->caps=!s->caps;continue;}
        if(k==83) {s->num_lock=!s->num_lock;continue;}
        uint8_t bytes[REPL_KEY_BYTES];size_t n=repl_key_x(s->layout,k,r->modifiers,s->caps,s->num_lock,s->xterm,bytes);
        if(n && !append(s,bytes,n,now)) return;
        if(n && repeatable(k,r->modifiers)) {s->repeat_key=k;s->repeat_at=now+500;}
    }
    memcpy(s->previous,r->keys,sizeof(s->previous));
}
void repl_input_tick(repl_input_t* s, uint32_t now) {
    if(s->count && (uint32_t)(now-s->queued_at)>250) {repl_input_fault(s);return;}
    if(!s->armed || !s->repeat_key || (int32_t)(now-s->repeat_at)<0) return;
    s->repeat_at=now+50; // no catch-up bursts after a scheduling gap
    if(!repeatable(s->repeat_key,s->modifiers)) return;
    uint8_t bytes[REPL_KEY_BYTES];size_t n=repl_key_x(s->layout,s->repeat_key,s->modifiers,s->caps,s->num_lock,s->xterm,bytes);
    append(s,bytes,n,now);
}
size_t repl_input_peek(const repl_input_t* s, uint8_t* out, size_t n) {
    if(n>s->count) n=s->count;
    memcpy(out,s->bytes,n);return n;
}
void repl_input_consume(repl_input_t* s, size_t n) {
    if(n>s->count) n=s->count;
    s->count-=n;memmove(s->bytes,s->bytes+n,s->count);
}
