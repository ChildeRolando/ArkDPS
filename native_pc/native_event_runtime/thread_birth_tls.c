/* The loader owns one zero-initialized FILETIME per OS thread. The cache
   stores no lane, pool or handle and needs no constructor or destructor. */
static _Thread_local unsigned long long birth;

unsigned long long *arkdps_thread_birth_cache(void)
{
    return &birth;
}
