#pragma once
#include "android_startup.h"
#include <dlfcn.h>
#include <link.h>
#include <cstring>
#include <stdexcept>
#include <string>
#include <cstdint>

// Only the already loaded, build-checked IL2CPP image is a bridge capability.
// Never resolve a requested symbol through the global loader namespace.
namespace arkdps::android {
inline constexpr char library[]="libil2cpp.so";
struct Image {
    std::uintptr_t base=0;
    std::uint32_t size=0;
    unsigned matches=0;
    bool contains(std::uintptr_t p) const noexcept {return p>=base && p-base<size;}
};
inline const Image& image() {
    static const Image result=[] {
        Image found;
        dl_iterate_phdr([](dl_phdr_info* info,std::size_t,void* arg) {
            if (!info->dlpi_name) return 0;
            const auto* slash=std::strrchr(info->dlpi_name,'/');
            if (std::strcmp(slash?slash+1:info->dlpi_name,library)!=0) return 0;
            auto& image=*static_cast<Image*>(arg);
            ++image.matches;
            image.base=info->dlpi_addr;
            for (unsigned i=0;i<info->dlpi_phnum;++i) {
                const auto& h=info->dlpi_phdr[i];
                if (h.p_type!=PT_LOAD) continue;
                if (h.p_vaddr>UINT32_MAX || h.p_memsz>UINT32_MAX-h.p_vaddr) {image.size=0; return 1;}
                if (image.size<h.p_vaddr+h.p_memsz) image.size=h.p_vaddr+h.p_memsz;
            }
            return 0;
        },&found);
        if (found.matches!=1 || !found.base || !found.size)
            throw std::runtime_error(binding::identity);
        return found;
    }();
    return result;
}
inline bool owns(std::uintptr_t p) {
    if (!image().contains(p)) return false;
    Dl_info info{};
    return dladdr(reinterpret_cast<void*>(p),&info) && reinterpret_cast<std::uintptr_t>(info.dli_fbase)==image().base;
}
// The build owns the names. Only the in-process platform adapter resolves
// them, once, before the worker is created. Never retain the adapter's buffer.
struct Import {const char* name; void* address=nullptr;};
inline const Import* imports=nullptr;

inline void bind(Import* entries,void* const* addresses,std::size_t count) {
    if(imports || !entries || (count && !addresses))throw std::runtime_error(binding::identity);
    for(std::size_t i=0;i<count;++i) {
        auto& item=entries[i];
        if(!item.name)throw std::runtime_error(binding::identity);
        auto* address=addresses[i];
        // Optional capabilities probe for missing exports. Preserve absence.
        if(!address)continue;
        Dl_info info{};
        const auto& selected=image();
        if(!selected.contains(reinterpret_cast<std::uintptr_t>(address)) ||
           !dladdr(address,&info) || reinterpret_cast<std::uintptr_t>(info.dli_fbase)!=selected.base ||
           info.dli_saddr!=address || !info.dli_sname || std::strcmp(info.dli_sname,item.name))
            throw std::runtime_error(binding::owner);
    }
    if(entries[count].name)throw std::runtime_error(binding::identity);
    for(std::size_t i=0;i<count;++i)entries[i].address=addresses[i];
    imports=entries;
}

inline void* exported(const std::string& name,const std::string& symbol) {
    if (name!=library || symbol.rfind("il2cpp_",0)!=0 || symbol.find('\0')!=std::string::npos)
        throw std::runtime_error("only official IL2CPP exports may be called");
    if(imports)for(auto* item=imports;item->name;++item) {
        if(symbol==item->name && item->address)return item->address;
    }
    throw std::runtime_error(binding::absent);
}
}
