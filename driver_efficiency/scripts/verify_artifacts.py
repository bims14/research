"""Compare Parquet outputs with every value in the independent SQLite tables."""
import gzip
import hashlib
from itertools import zip_longest
from struct import unpack_from
from common import OUT,db,write_json

class Compact:
    def __init__(self,data,at=0):
        self.data=data;self.at=at
    def byte(self):
        n=self.data[self.at];self.at+=1
        return n
    def varint(self):
        n=shift=0
        while True:
            b=self.byte()
            n|=(b&127)<<shift
            if b<128: return n
            shift+=7
    def number(self):
        n=self.varint()
        return (n>>1)^-(n&1)
    def item(self,k):
        if k in (4,5,6): return self.number()
        if k==8:
            n=self.varint()
            b=self.data[self.at:self.at+n];self.at+=n
            return b.decode()
        if k==9:
            tag=self.byte()
            n=tag>>4
            if n==15: n=self.varint()
            return [self.item(tag&15) for _ in range(n)]
        if k==12: return self.record()
        raise ValueError(k)
    def record(self):
        fields={};idx=0
        while (tag:=self.byte()):
            idx=idx+(tag>>4) if tag>>4 else self.number()
            fields[idx]=self.item(tag&15)
        return fields

def file_rows(path):
    try:
        import pyarrow.parquet as pq
    except ImportError:
        pass
    else:
        pf=pq.ParquetFile(path)
        for batch in pf.iter_batches():
            for row in batch.to_pylist(): yield tuple(row.values())
        return
    b=path.read_bytes()
    assert b[:4]==b[-4:]==b'PAR1'
    footer_size=unpack_from('<I',b,len(b)-8)[0]
    schema=Compact(b,len(b)-8-footer_size).record()
    assert schema[6]=='Drivee research parquet_lite', 'Install PyArrow to verify files produced by another writer'
    total=0
    for group in schema[4]:
        columns=[]
        for chunk in group[1]:
            meta=chunk[3]
            decoder=Compact(b,meta[9]); page=decoder.record()
            assert page[1]==0 and meta[4]==2 and page[5][1]==group[3]
            data=gzip.decompress(b[decoder.at:decoder.at+page[3]])
            assert len(data)==page[2]
            n=unpack_from('<I',data)[0]
            levels=Compact(data,4)
            defs=[]
            while levels.at<n+4:
                run=levels.varint()
                assert run%2==0
                defs.extend([levels.byte()]*(run//2))
            assert levels.at==n+4 and len(defs)==group[3]
            vals=[];at=n+4
            for has in defs:
                if not has: value=None
                elif meta[1]==2: value=unpack_from('<q',data,at)[0];at+=8
                elif meta[1]==5: value=unpack_from('<d',data,at)[0];at+=8
                elif meta[1]==6:
                    size=unpack_from('<I',data,at)[0];at+=4
                    value=data[at:at+size].decode();at+=size
                else: raise ValueError(meta[1])
                vals.append(value)
            assert at==len(data)
            columns.append(vals)
        for row in zip(*columns):
            total+=1
            yield row
    assert total==schema[3]

c=db(); status={}
for name,sort in [('shift_metrics','shift_id'),('driver_metrics','driver_id'),('zone_metrics','zone,day,hour')]:
    path=OUT/(name+'.parquet')
    q=c.execute(f'SELECT * FROM {name} ORDER BY {sort}')
    n=0
    for a,b in zip_longest(q,file_rows(path)):
        assert a is not None and b is not None and tuple(a)==b,(name,tuple(a) if a else None,b)
        n+=1
    status[name]=dict(rows=n,absolute_path=path.name,columns=len(q.description),
        values_checked=n*len(q.description),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    print('Parquet cells verified vs SQLite:',name,n*len(q.description))
write_json('validation.json',status)
