#!/usr/bin/env python3
"""Optional CPU JIT kernel for compact single-Trap CX-DAG makespan."""
from __future__ import annotations
import numpy as np
try:
    from numba import njit
    NUMBA_AVAILABLE=True
except ImportError:
    NUMBA_AVAILABLE=False
    def njit(*args,**kwargs):
        def wrap(fn):return fn
        return wrap


@njit(cache=True)
def _higher_priority(a,b,cp,tie):
    if cp[a]!=cp[b]:return cp[a]>cp[b]
    return tie[a]<tie[b]


@njit(cache=True)
def _heap_push(heap,size,item,cp,tie):
    i=size;heap[i]=item;size+=1
    while i>0:
        parent=(i-1)//2
        if not _higher_priority(heap[i],heap[parent],cp,tie):break
        tmp=heap[i];heap[i]=heap[parent];heap[parent]=tmp;i=parent
    return size


@njit(cache=True)
def _heap_pop(heap,size,cp,tie):
    top=heap[0];size-=1
    if size:
        heap[0]=heap[size];i=0
        while True:
            left=2*i+1;right=left+1;best=i
            if left<size and _higher_priority(heap[left],heap[best],cp,tie):best=left
            if right<size and _higher_priority(heap[right],heap[best],cp,tie):best=right
            if best==i:break
            tmp=heap[i];heap[i]=heap[best];heap[best]=tmp;i=best
    return top,size


@njit(cache=True)
def numba_compact_cx_cost(indptr,pred_indices,ion_masks,tie_ranks,k,tau_us=100):
    n=len(ion_masks)
    if n==0:return 0
    m=len(pred_indices)
    indeg=np.empty(n,np.int64);succ_count=np.zeros(n,np.int64)
    for v in range(n):
        indeg[v]=indptr[v+1]-indptr[v]
        for x in range(indptr[v],indptr[v+1]):succ_count[pred_indices[x]]+=1
    succ_indptr=np.empty(n+1,np.int64);succ_indptr[0]=0
    for v in range(n):succ_indptr[v+1]=succ_indptr[v]+succ_count[v]
    succ=np.empty(m,np.int64);cursor=succ_indptr[:-1].copy()
    for child in range(n):
        for x in range(indptr[child],indptr[child+1]):
            parent=pred_indices[x];succ[cursor[parent]]=child;cursor[parent]+=1
    temp=indeg.copy();queue=np.empty(n,np.int64);head=0;tail=0
    for v in range(n):
        if temp[v]==0:queue[tail]=v;tail+=1
    topo=np.empty(n,np.int64);ntopo=0
    while head<tail:
        v=queue[head];head+=1;topo[ntopo]=v;ntopo+=1
        for x in range(succ_indptr[v],succ_indptr[v+1]):
            child=succ[x];temp[child]-=1
            if temp[child]==0:queue[tail]=child;tail+=1
    if ntopo!=n:return -1
    cp=np.empty(n,np.int64)
    for oi in range(n):
        v=topo[n-1-oi];best=0
        for x in range(succ_indptr[v],succ_indptr[v+1]):
            child=succ[x]
            if cp[child]>best:best=cp[child]
        cp[v]=tau_us+best

    heap=np.empty(n,np.int64);hsize=0
    for v in range(n):
        if indeg[v]==0:hsize=_heap_push(heap,hsize,v,cp,tie_ranks)
    finished=0;waves=0
    deferred=np.empty(n,np.int64);selected=np.empty(k,np.int64)
    while finished<n:
        nd=0;ns=0;mask=np.int64(0)
        while hsize>0 and ns<k:
            v,hsize=_heap_pop(heap,hsize,cp,tie_ranks)
            if mask & ion_masks[v]:deferred[nd]=v;nd+=1
            else:
                selected[ns]=v;ns+=1;mask|=ion_masks[v]
        for i in range(nd):hsize=_heap_push(heap,hsize,deferred[i],cp,tie_ranks)
        if ns==0:return -1
        for i in range(ns):
            v=selected[i];finished+=1
            for x in range(succ_indptr[v],succ_indptr[v+1]):
                child=succ[x];indeg[child]-=1
                if indeg[child]==0:hsize=_heap_push(heap,hsize,child,cp,tie_ranks)
        waves+=1
    return waves*tau_us


def masks_to_csr(predecessor_masks):
    n=len(predecessor_masks);counts=[int(mask).bit_count() for mask in predecessor_masks]
    indptr=np.empty(n+1,dtype=np.int64);indptr[0]=0
    for i,count in enumerate(counts):indptr[i+1]=indptr[i]+count
    edges=np.empty(int(indptr[-1]),dtype=np.int64)
    for i,mask0 in enumerate(predecessor_masks):
        mask=int(mask0);pos=int(indptr[i])
        while mask:
            bit=mask&-mask;edges[pos]=bit.bit_length()-1;pos+=1;mask^=bit
    return indptr,edges
