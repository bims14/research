"""Small offline writer for flat Parquet V1 tables; prefers PyArrow if installed.

Only INT64, DOUBLE and UTF-8, nullable fields, PLAIN values, RLE definition
levels and GZIP pages. Format: parquet.apache.org/docs/file-format/ and the
Apache parquet.thrift definitions. Use a production library for other schemas.
"""
import gzip
import itertools
from struct import pack

STOP, I32, I64, BYTES, LIST, STRUCT = 0, 5, 6, 8, 9, 12
INT64, DOUBLE, BYTE_ARRAY, OPTIONAL, PLAIN, RLE, GZIP, DATA_PAGE = 2, 5, 6, 1, 0, 3, 2, 0

def var(n):
    out = bytearray()
    while n >= 128:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)

def integer(n):
    return var(2*n if n>=0 else -2*n-1)

def blob(b):
    if isinstance(b,str):
        b=b.encode()
    return var(len(b))+b

def seq(t, xs):
    xs=list(xs)
    n=len(xs)
    prefix=bytes([(min(n,15)<<4)|t])+(var(n) if n>=15 else b'')
    return prefix+b''.join(xs)

def struct(*fields):
    prev=0
    out=bytearray()
    for field,t,payload in fields:
        delta=field-prev
        if 0 < delta < 16:
            out.append((delta<<4)|t)
        else:
            out.append(t)
            out.extend(integer(field))
        out.extend(payload)
        prev=field
    out.append(STOP)
    return bytes(out)

def number(i,n,t=I32): return (i,t,integer(n))
def string(i,s): return (i,BYTES,blob(s))
def nested(i,s): return (i,STRUCT,s)
def repeated(i,t,xs): return (i,LIST,seq(t,xs))

def write(path, schema, rows, batch_size=8192):
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        pass
    else:
        types={'i':pa.int64(),'f':pa.float64(),'s':pa.string()}
        pa_schema=pa.schema([(n,types[t]) for n,t in schema])
        with pq.ParquetWriter(path,pa_schema,compression='gzip') as w:
            iterator=iter(rows)
            while batch:=list(itertools.islice(iterator,batch_size)):
                w.write_table(pa.Table.from_pylist([dict(zip((n for n,_ in schema),r)) for r in batch],schema=pa_schema))
        return
    physical = {'i':INT64,'f':DOUBLE,'s':BYTE_ARRAY}
    field_schema=[struct(string(4,'schema'),number(5,len(schema)))]
    for name,typ in schema:
        fields=[number(1,physical[typ]),number(3,OPTIONAL),string(4,name)]
        if typ=='s':
            fields.append(number(6,0))     # ConvertedType.UTF8
        field_schema.append(struct(*fields))
    row_groups=[]
    nrows=0
    iterator=iter(rows)
    with path.open('wb') as file:
        file.write(b'PAR1')
        while batch:=list(itertools.islice(iterator,batch_size)):
            nrows+=len(batch)
            chunks=[]
            total=compressed_total=0
            for (name,typ),values in zip(schema,zip(*batch)):
                levels=bytearray()
                for valid,group in itertools.groupby(values,key=lambda v:v is not None):
                    levels.extend(var(2*sum(1 for _ in group)))
                    levels.append(int(valid))
                values=(v for v in values if v is not None)
                if typ=='i':
                    data=b''.join(pack('<q',int(v)) for v in values)
                elif typ=='f':
                    data=b''.join(pack('<d',float(v)) for v in values)
                else:
                    data=b''.join(pack('<I',len(b))+b for b in (str(v).encode() for v in values))
                payload=pack('<I',len(levels))+levels+data
                compressed=gzip.compress(payload,mtime=0)
                header=struct(number(1,DATA_PAGE),number(2,len(payload)),number(3,len(compressed)),
                    nested(5,struct(number(1,len(batch)),number(2,PLAIN),number(3,RLE),number(4,RLE))))
                offset=file.tell()
                file.write(header)
                file.write(compressed)
                size=len(header)+len(payload)
                zipped=len(header)+len(compressed)
                total+=size
                compressed_total+=zipped
                metadata=struct(number(1,physical[typ]),repeated(2,I32,[integer(PLAIN),integer(RLE)]),
                    repeated(3,BYTES,[blob(name)]),number(4,GZIP),number(5,len(batch),I64),
                    number(6,size,I64),number(7,zipped,I64),number(9,offset,I64))
                chunks.append(struct(number(2,offset,I64),nested(3,metadata)))
            row_groups.append(struct(repeated(1,STRUCT,chunks),number(2,total,I64),
                number(3,len(batch),I64),number(6,compressed_total,I64)))
        footer=struct(number(1,1),repeated(2,STRUCT,field_schema),number(3,nrows,I64),
            repeated(4,STRUCT,row_groups),string(6,'Drivee research parquet_lite'))
        file.write(footer)
        file.write(pack('<I',len(footer))+b'PAR1')
