#pragma once
#include "native_capture.h"
#include <cstring>

namespace arkdps::capture::descriptor {
// Private, same-process transport only. Never persist this representation.
// Version 1 removes contiguous offsets, repeated zero failure addresses and
// native alignment padding. No field, witness, source or read is elided.
constexpr std::uint8_t version=1, raw_reads=2;
struct Range {
    std::uintptr_t address;
    std::uint16_t id, role, bytes, guard_point;
};
struct State {
    std::uint16_t id, role, final_segment, begin, end, guard_id, checkpoint;
    std::uint8_t error, flags;
};
static_assert(sizeof(Range)==16 && sizeof(State)==16);
constexpr unsigned required_bit=4, attempted_bit=8;
constexpr std::size_t attempt_size=sizeof(std::uintptr_t)+sizeof(std::uint32_t);
static_assert(max_guards<=4096 && sizeof(Range)<=sizeof(Segment)
    && sizeof(State)+attempt_size<=sizeof(FieldState));

// A noncanonical shape is sent unchanged using the original full layout.
// Capacity is the already bounded per-lane scratch buffer.
inline std::size_t encode(const Snapshot& snapshot,std::byte* out,std::size_t capacity) noexcept {
    if(snapshot.segment_count>max_segments || snapshot.field_count>max_fields
        || !snapshot.field_count || snapshot.byte_count>max_bytes
        || capacity<snapshot.segment_count*sizeof(Range)+snapshot.field_count*(sizeof(State)+attempt_size))return 0;
    std::size_t n=0;
    std::uint32_t offset=0;
    for(unsigned i=0;i<snapshot.segment_count;++i) {
        const auto& s=snapshot.segments[i];
        if(s.offset!=offset || s.size>UINT16_MAX || s.guard_id>=4096 || s.checkpoint>=16)return 0;
        const Range range{s.address,s.field_id,s.role,static_cast<std::uint16_t>(s.size),
            static_cast<std::uint16_t>((s.checkpoint<<12)|s.guard_id)};
        std::memcpy(out+n,&range,sizeof range); n+=sizeof range;
        offset+=s.size;
    }
    if(offset!=snapshot.byte_count)return 0;
    for(unsigned i=0;i<snapshot.field_count;++i) {
        const auto& f=snapshot.fields[i];
        if(f.checkpoint>UINT16_MAX || static_cast<unsigned>(f.guard)>3)return 0;
        unsigned flags=static_cast<unsigned>(f.guard)|(f.required?required_bit:0);
        if(f.attempted_address || f.attempted_size) {
            flags|=attempted_bit;
            std::memcpy(out+n,&f.attempted_address,sizeof f.attempted_address);n+=sizeof f.attempted_address;
            std::memcpy(out+n,&f.attempted_size,sizeof f.attempted_size);n+=sizeof f.attempted_size;
        }
        const State field{f.id,f.role,f.final_segment,f.segment_begin,f.segment_end,f.guard_id,
            static_cast<std::uint16_t>(f.checkpoint),static_cast<std::uint8_t>(f.error),static_cast<std::uint8_t>(flags)};
        std::memcpy(out+n,&field,sizeof field); n+=sizeof field;
    }
    return n;
}

// Expand backwards in the consumer's existing record buffer before any JS
// lease is created. The body stays owned. Reject corruption, never re-read.
inline bool expand(std::byte* data,std::size_t capacity,std::size_t& length,
                   unsigned segments,unsigned fields,unsigned bytes) noexcept {
    if(segments>max_segments || !fields || fields>max_fields || bytes>max_bytes || length>capacity)return false;
    const auto ranges=segments*sizeof(Range), segment_end=segments*sizeof(Segment);
    const auto metadata=segment_end+fields*sizeof(FieldState);
    if(metadata+bytes>capacity || length<ranges+fields*sizeof(State)+bytes
        || length>ranges+fields*(sizeof(State)+attempt_size)+bytes)return false;
    auto cursor=length-bytes;
    std::memmove(data+metadata,data+cursor,bytes);
    for(unsigned i=fields;i>0;--i) {
        State wire;
        if(cursor<ranges+sizeof wire)return false;
        cursor-=sizeof wire; std::memcpy(&wire,data+cursor,sizeof wire);
        if(wire.flags>15 || wire.error>static_cast<unsigned>(Error::budget_exhausted)
            || wire.begin>wire.end || wire.end>segments || wire.guard_id>=max_guards
            || (wire.final_segment!=0xffff && wire.final_segment>=segments))return false;
        FieldState f{wire.id,wire.role,static_cast<Error>(wire.error),wire.final_segment,0,0,
            wire.checkpoint,wire.begin,wire.end,wire.guard_id,static_cast<Guard>(wire.flags&3u),
            (wire.flags&required_bit)!=0};
        if(wire.flags&attempted_bit) {
            if(cursor<ranges+attempt_size)return false;
            cursor-=sizeof f.attempted_size;std::memcpy(&f.attempted_size,data+cursor,sizeof f.attempted_size);
            cursor-=sizeof f.attempted_address;std::memcpy(&f.attempted_address,data+cursor,sizeof f.attempted_address);
        }
        const auto dest=segment_end+(i-1)*sizeof f;
        if(dest<cursor)return false;
        std::memcpy(data+dest,&f,sizeof f);
    }
    if(cursor!=ranges)return false;
    std::uint32_t offset=bytes;
    for(unsigned i=segments;i>0;--i) {
        Range wire;
        std::memcpy(&wire,data+(i-1)*sizeof wire,sizeof wire);
        if(wire.bytes>offset)return false;
        offset-=wire.bytes;
        const Segment s{wire.address,wire.id,wire.role,offset,wire.bytes,
            static_cast<std::uint16_t>(wire.guard_point&4095u),static_cast<std::uint32_t>(wire.guard_point>>12)};
        std::memcpy(data+(i-1)*sizeof s,&s,sizeof s);
    }
    if(offset)return false;
    length=metadata+bytes;
    return true;
}
} // namespace arkdps::capture::descriptor
