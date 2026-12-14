/* A private exception scope for a single in-process read. A successful read
   or permission check in this callback cannot pin the page or its mapping.
   Do not install a process handler, retry faults or change page protection. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <string.h>

static int source_fault(const EXCEPTION_POINTERS *info, const void *from, SIZE_T size)
{
    const EXCEPTION_RECORD *r = info->ExceptionRecord;
    return (r->ExceptionCode == EXCEPTION_ACCESS_VIOLATION ||
            r->ExceptionCode == EXCEPTION_IN_PAGE_ERROR ||
            r->ExceptionCode == EXCEPTION_GUARD_PAGE)
        && r->NumberParameters >= 2 && r->ExceptionInformation[0] == 0
        && r->ExceptionInformation[1] - (ULONG_PTR)from < size;
}

int arkdps_observed_page_copy(void *to, const void *from, SIZE_T size)
{
    __try {
        memcpy(to, from, size);
        return 1;
    } __except(source_fault(GetExceptionInformation(), from, size)) {
        return 0;
    }
}
