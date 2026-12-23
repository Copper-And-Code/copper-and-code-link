// SPDX-License-Identifier: MIT
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "repl_input.h"
static void expect(repl_layout_t layout,uint8_t key,uint8_t mods,const char* text) {
    uint8_t out[REPL_KEY_BYTES];size_t n=repl_key(layout,key,mods,false,true,out);
    assert(n==strlen(text) && !memcmp(out,text,n));
}
static void expectx(uint8_t key,uint8_t mods,const char* text) {
    uint8_t out[REPL_KEY_BYTES];size_t n=repl_key_x(REPL_LAYOUT_US,key,mods,false,true,true,out);
    if(n!=strlen(text) || memcmp(out,text,n)) {fprintf(stderr,"key %u mods %02x: %u bytes\n",key,mods,(unsigned)n);assert(0);}
}
static void report(repl_input_t* s,uint8_t mods,uint8_t key,uint32_t now) {
    repl_report_t r={.modifiers=mods,.keys={key},.time_ms=now};repl_input_feed(s,&r,now);
}
static void queued(repl_input_t* s,const uint8_t* expected,size_t n) {
    uint8_t bytes[REPL_QUEUE_BYTES];size_t count=repl_input_peek(s,bytes,sizeof(bytes));
    assert(count==n && !memcmp(bytes,expected,n));repl_input_consume(s,count);
}
static void text(repl_input_t* s,const char* value) {queued(s,(const uint8_t*)value,strlen(value));}
int main(void) {
    // All letters, case, and Ctrl bytes. Ctrl+M must be CR, never an emulator menu.
    for(unsigned i=0;i<26;i++) {
        uint8_t out[8];size_t n=repl_key(REPL_LAYOUT_US,4+i,0,false,true,out);
        assert(n==1 && out[0]=='a'+i);
        n=repl_key(REPL_LAYOUT_IT,4+i,2,false,true,out);assert(n==1 && out[0]=='A'+i);
        n=repl_key(REPL_LAYOUT_US,4+i,0,true,true,out);assert(n==1 && out[0]=='A'+i);
        n=repl_key(REPL_LAYOUT_US,4+i,2,true,true,out);assert(n==1 && out[0]=='a'+i);
        n=repl_key(REPL_LAYOUT_US,4+i,1,false,true,out);assert(n==1 && out[0]==i+1);
    }
    expect(REPL_LAYOUT_US,31,2,"@");expect(REPL_LAYOUT_IT,31,2,"\"");
    expect(REPL_LAYOUT_US,47,0,"[");expect(REPL_LAYOUT_US,47,2,"{");
    expect(REPL_LAYOUT_US,48,0,"]");expect(REPL_LAYOUT_US,48,2,"}");
    expect(REPL_LAYOUT_US,49,0,"\\");expect(REPL_LAYOUT_US,49,2,"|");
    expect(REPL_LAYOUT_US,51,2,":");expect(REPL_LAYOUT_US,52,0,"'");
    expect(REPL_LAYOUT_US,52,2,"\"");expect(REPL_LAYOUT_US,45,2,"_");
    expect(REPL_LAYOUT_IT,47,0,"\xc3\xa8");expect(REPL_LAYOUT_IT,47,2,"\xc3\xa9");
    expect(REPL_LAYOUT_IT,46,0,"\xc3\xac");expect(REPL_LAYOUT_IT,49,0,"\xc3\xb9");
    expect(REPL_LAYOUT_IT,51,0,"\xc3\xb2");expect(REPL_LAYOUT_IT,52,0,"\xc3\xa0");
    expect(REPL_LAYOUT_IT,32,2,"\xc2\xa3");expect(REPL_LAYOUT_IT,52,2,"\xc2\xb0");
    expect(REPL_LAYOUT_IT,47,64,"[");expect(REPL_LAYOUT_IT,48,64,"]");
    expect(REPL_LAYOUT_IT,47,66,"{");expect(REPL_LAYOUT_IT,48,66,"}");
    expect(REPL_LAYOUT_IT,51,64,"@");expect(REPL_LAYOUT_IT,52,64,"#");
    expect(REPL_LAYOUT_IT,8,64,"\xe2\x82\xac");expect(REPL_LAYOUT_IT,8,5,"\xe2\x82\xac");
    expect(REPL_LAYOUT_IT,53,0,"\\");expect(REPL_LAYOUT_IT,53,2,"|");
    expect(REPL_LAYOUT_IT,54,64,"<");expect(REPL_LAYOUT_IT,55,64,">");
    expect(REPL_LAYOUT_IT,46,64,"~");expect(REPL_LAYOUT_IT,45,64,"`");
    expect(REPL_LAYOUT_US,40,0,"\r");expect(REPL_LAYOUT_US,42,0,"\b");
    expect(REPL_LAYOUT_US,43,0,"\t");expect(REPL_LAYOUT_US,41,0,"\x1b");
    expect(REPL_LAYOUT_US,82,0,"\x1b[A");expect(REPL_LAYOUT_US,81,0,"\x1b[B");
    expect(REPL_LAYOUT_US,79,0,"\x1b[C");expect(REPL_LAYOUT_US,80,0,"\x1b[D");
    expect(REPL_LAYOUT_US,76,0,"\x1b[3~");expect(REPL_LAYOUT_US,74,0,"\x1b[H");
    expect(REPL_LAYOUT_US,75,0,"\x1b[5~");expect(REPL_LAYOUT_IT,75,0,"\x1b[5~");
    expect(REPL_LAYOUT_US,78,0,"\x1b[6~");expect(REPL_LAYOUT_IT,78,0,"\x1b[6~");
    uint8_t navigation[8];
    assert(repl_key(REPL_LAYOUT_US,97,0,false,false,navigation)==4 && !memcmp(navigation,"\x1b[5~",4));
    assert(repl_key(REPL_LAYOUT_IT,91,0,false,false,navigation)==4 && !memcmp(navigation,"\x1b[6~",4));
    expect(REPL_LAYOUT_US,77,0,"\x1b[F");expect(REPL_LAYOUT_US,69,0,"");
    expect(REPL_LAYOUT_US,4,8,"");expect(REPL_LAYOUT_US,4,4,"");
    uint8_t out[8];assert(repl_key(REPL_LAYOUT_US,44,1,false,true,out)==1 && out[0]==0);
    assert(repl_key(REPL_LAYOUT_US,89,0,false,true,out)==1 && out[0]=='1');
    assert(repl_key(REPL_LAYOUT_US,90,0,false,false,out)==3 && !memcmp(out,"\x1b[B",3));

    repl_input_t s;repl_input_init(&s,REPL_LAYOUT_US);
    report(&s,0,4,0);assert(!s.armed && s.count==0); // held at attach is not replayed
    report(&s,0,0,1);assert(s.armed);
    report(&s,0,4,2);report(&s,0,4,3);text(&s,"a"); // duplicate HID is not duplicate text
    repl_input_tick(&s,501);text(&s,"");
    repl_input_tick(&s,502);text(&s,"a");
    repl_input_tick(&s,552);text(&s,"a");
    report(&s,0,0,553);repl_input_tick(&s,900);text(&s,"");
    report(&s,1,6,901);queued(&s,(const uint8_t*)"\x03",1);
    repl_input_tick(&s,1500);text(&s,""); // Ctrl+C is not repeated
    report(&s,0,0,1501);report(&s,1,16,1502);text(&s,"\r"); // Ctrl+M
    report(&s,0,0,1503);report(&s,1,44,1504);const uint8_t nul=0;queued(&s,&nul,1);
    report(&s,0,0,1505);report(&s,0,57,1506);report(&s,0,0,1507);
    report(&s,0,4,1508);text(&s,"A");
    report(&s,0,0,1509);report(&s,2,4,1510);text(&s,"a");
    // A release and next press while USB is busy must both survive, in order.
    repl_input_init(&s,REPL_LAYOUT_US);report(&s,0,0,2000);
    report(&s,0,4,2001);report(&s,0,0,2002);report(&s,0,5,2003);report(&s,0,0,2004);text(&s,"ab");
    // Rollover, stale input and explicit fault drop text and require neutral.
    report(&s,0,6,2005);report(&s,0,1,2006);assert(!s.armed && !s.count);
    report(&s,0,6,2007);text(&s,"");report(&s,0,0,2008);report(&s,0,6,2009);text(&s,"c");
    repl_report_t stale={.time_ms=1000,.keys={4}};repl_input_feed(&s,&stale,2010);assert(!s.armed);
    report(&s,0,0,2011);report(&s,0,4,2012);repl_input_tick(&s,2263);assert(!s.armed && !s.count);
    // Binary queue pressure: no out-of-bounds writes, no partial event retained.
    repl_input_init(&s,REPL_LAYOUT_US);report(&s,0,0,3000);
    for(unsigned i=0;i<65;i++) {report(&s,0,82,3001+i*2);report(&s,0,0,3002+i*2);}
    assert(s.count<=REPL_QUEUE_BYTES && s.count%3==0);
    // UTF-8, partial draining and fresh timestamp sampled across cores.
    repl_input_init(&s,REPL_LAYOUT_IT);report(&s,0,0,4000);report(&s,0,47,4001);
    assert(repl_input_peek(&s,out,1)==1 && out[0]==0xc3);repl_input_consume(&s,1);
    const uint8_t suffix=0xa8;queued(&s,&suffix,1);
    repl_input_fault(&s);repl_report_t future={.time_ms=5001};repl_input_feed(&s,&future,5000);assert(s.armed);
    repl_input_fault(&s);report(&s,0,0,UINT32_MAX-10);report(&s,0,4,UINT32_MAX-9);text(&s,"a");
    // All possible usages/modifiers stay within the documented per-key bound.
    for(unsigned layout=0;layout<2;layout++) for(unsigned key=0;key<256;key++)
        for(unsigned mods=0;mods<256;mods++) assert(repl_key(layout,key,mods,false,true,out)<=REPL_KEY_BYTES);
    // xterm forms (INPUT_MODE bit 4): off above, the REPL's keys only
    expectx(82,0,"\x1b[A");expectx(80,0x01,"\x1b[1;5D");expectx(82,0x02,"\x1b[1;2A");
    expectx(79,0x04,"\x1b[1;3C");expectx(74,0,"\x1b[H");expectx(77,0x05,"\x1b[1;7F");
    expectx(73,0,"\x1b[2~");expectx(76,0,"\x1b[3~");expectx(75,0x02,"\x1b[5;2~");expectx(78,0,"\x1b[6~");
    expectx(58,0,"\x1bOP");expectx(61,0,"\x1bOS");expectx(58,0x02,"\x1b[1;2P");
    expectx(62,0,"\x1b[15~");expectx(62,0x02,"\x1b[15;2~");expectx(63,0,"\x1b[17~");
    expectx(67,0,"\x1b[21~");expectx(68,0,"\x1b[23~");expectx(69,0,"\x1b[24~");expectx(69,0x07,"\x1b[24;8~");
    expectx(43,0x02,"\x1b[Z");expectx(43,0,"\t");
    expectx(9,0x04,"\x1b" "f");expectx(9,0x06,"\x1b" "F");expectx(27,0x40,"\x1bx"); // US RightAlt is Alt
    expectx(41,0x04,"\x1b\x1b");expectx(4,0x05,"\x1b\x01");expectx(4,0x08,""); // GUI: nothing
    {uint8_t o[8];assert(repl_key_x(REPL_LAYOUT_IT,8,0x40,false,true,true,o)==3 && !memcmp(o,"\xe2\x82\xac",3));} // AltGr stays
    {uint8_t o[8];assert(repl_key_x(REPL_LAYOUT_IT,9,0x04,false,true,true,o)==2 && !memcmp(o,"\x1b" "f",2));} // IT LeftAlt is Alt
    expect(REPL_LAYOUT_US,62,0,"");expect(REPL_LAYOUT_US,9,4,"");expect(REPL_LAYOUT_US,80,1,"\x1b[D");
    repl_input_init(&s,REPL_LAYOUT_US);s.xterm=true;report(&s,0,0,6000);
    report(&s,0x04,9,6001);report(&s,0,0,6002);report(&s,0,62,6003);report(&s,0,0,6004);text(&s,"\x1b" "f\x1b[15~");
    for(unsigned layout=0;layout<2;layout++) for(unsigned key=0;key<256;key++)
        for(unsigned mods=0;mods<256;mods++) assert(repl_key_x(layout,key,mods,false,true,true,out)<=REPL_KEY_BYTES);
    puts("test_repl_input: PASS (US/IT, terminal controls, xterm forms, repeat, queue)");
}
