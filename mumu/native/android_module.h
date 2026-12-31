#pragma once
#include "android_startup.h"
#include <dlfcn.h>
#include <limits.h>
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
    char path[PATH_MAX]{};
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
            if (++image.matches!=1) return 1;
            // The loader owns dlpi_name. Preserve the full identity while
            // iterating, without throwing or retaining its borrowed storage.
            const auto bytes=std::strlen(info->dlpi_name)+1;
            if (bytes>sizeof(image.path))return 1;
            std::memcpy(image.path,info->dlpi_name,bytes);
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
inline void* exported(const std::string& name,const std::string& symbol) {
    if (name!=library || symbol.rfind("il2cpp_",0)!=0 || symbol.find('\0')!=std::string::npos)
        throw std::runtime_error("only official IL2CPP exports may be called");
    // Name is the logical protocol key. Bind only to the loaded image
    // selected above, never to another library found by a basename search.
    const auto& selected=image();
    auto* module=dlopen(selected.path,RTLD_NOW|RTLD_NOLOAD);
    if(!module)throw std::runtime_error(binding::handle);
    auto* address=dlsym(module,symbol.c_str());
    const bool local=address && owns(reinterpret_cast<std::uintptr_t>(address));
    dlclose(module);
    if(!address)throw std::runtime_error(binding::absent);
    if(!local)throw std::runtime_error(binding::owner);
    return address;
}
}
